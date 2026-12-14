"""Fark güncellemesinin istemci tarafı (ADR 0094 Faz 1).

Manifest ve fark paketi GitHub sürüm varlıklarından seçilir, SHA-256 ile indirilir
ve kurucu çalıştırılmadan önce hazırlık klasöründe doğrulanır.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from artemis import update_check, update_delta
from artemis.update_check import StreamCallable, UpdateDownloadError, UpdateResult

MAX_MANIFEST_SIZE: int = 20_000_000
MAX_DELTA_SIZE: int = 1_500_000_000
ASSET_URL_PREFIX: str = "https://github.com/UmutErayAltay/artemis/releases/download/"

_VERSION_RE: re.Pattern[str] = re.compile(r"^\d+(\.\d+)*$")
_DIGEST_RE: re.Pattern[str] = re.compile(r"^sha256:([0-9a-fA-F]{64})$")
_SAFE_ASSET_NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9._-]+$")
_MANIFEST_NAME_RE: re.Pattern[str] = re.compile(r"^Artemis-Manifest-\d+(\.\d+)*\.json$")
_DELTA_NAME_RE: re.Pattern[str] = re.compile(r"^Artemis-Delta-\d+(\.\d+)*-to-\d+(\.\d+)*\.zip$")


class _AutoSentinel:
    """``download_update`` içinde kurulum klasörünün otomatik bulunması için işaretçi."""

    def __repr__(self) -> str:
        return "<AUTO>"


_AUTO = _AutoSentinel()


@dataclass(frozen=True)
class VerifiedAsset:
    url: str
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class DeltaPlan:
    from_version: str
    to_version: str
    manifest: VerifiedAsset
    delta: VerifiedAsset


@dataclass(frozen=True)
class PreparedLaunch:
    """Ayrık başlatılacak güncelleyici; uygulama bunu başlatıp kapanır."""

    program: Path
    args: list[str]


def normalize_version(tag: str) -> str:
    """Etiketteki tek baştaki ``v`` harfini atar; geçersiz sürümde boş dizgi döner."""
    if not isinstance(tag, str):
        return ""
    candidate = tag[1:] if tag.startswith("v") else tag
    return candidate if _VERSION_RE.fullmatch(candidate) else ""


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _pick_asset(
    assets: object,
    expected_name: str,
    name_re: re.Pattern[str],
    max_size: int,
) -> VerifiedAsset | None:
    """Beklenen addaki ve doğrulanabilir alanları olan varlığı seçer."""
    if not name_re.fullmatch(expected_name) or not isinstance(assets, list):
        return None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        if not isinstance(name, str) or name != expected_name:
            continue
        url = asset.get("browser_download_url")
        if not isinstance(url, str) or not url.startswith(ASSET_URL_PREFIX):
            continue
        size = asset.get("size")
        if isinstance(size, bool) or not isinstance(size, int):
            continue
        if not 1 <= size <= max_size:
            continue
        digest = asset.get("digest")
        if not isinstance(digest, str):
            continue
        digest_match = _DIGEST_RE.fullmatch(digest)
        if digest_match is None:
            continue
        return VerifiedAsset(url=url, name=name, size=size, sha256=digest_match.group(1).lower())
    return None


def pick_delta_plan(assets: object, current: str, latest_tag: str) -> DeltaPlan | None:
    """Güncel sürümden en yeni sürüme doğrulanmış manifest ve fark varlığını seçer."""
    from_version = normalize_version(current)
    to_version = normalize_version(latest_tag)
    if not from_version or not to_version:
        return None
    if _version_tuple(to_version) <= _version_tuple(from_version):
        return None
    manifest = _pick_asset(
        assets,
        f"Artemis-Manifest-{to_version}.json",
        _MANIFEST_NAME_RE,
        MAX_MANIFEST_SIZE,
    )
    if manifest is None:
        return None
    delta = _pick_asset(
        assets,
        f"Artemis-Delta-{from_version}-to-{to_version}.zip",
        _DELTA_NAME_RE,
        MAX_DELTA_SIZE,
    )
    if delta is None:
        return None
    return DeltaPlan(
        from_version=from_version,
        to_version=to_version,
        manifest=manifest,
        delta=delta,
    )


def frozen_install_dir() -> Path | None:
    """Dondurulmuş Windows kurulumunda güncelleyici yanındaki klasörü döndürür."""
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return None
    install_dir = Path(sys.executable).parent
    if not (install_dir / "artemis-updater.exe").is_file():
        return None
    return install_dir


_WORK_PREFIX = "artemis-update-"


def sweep_stale_work_dirs(root: Path | None = None, *, min_age: float = 86400.0) -> int:
    """Önceki güncellemelerden kalan eski `artemis-update-*` geçici klasörlerini siler (U4).

    Başarılı hazırlıkta güncelleyici bu klasörden çalışır; bu yüzden yalnız eskiler silinir.
    """
    base = root or Path(tempfile.gettempdir())
    removed = 0
    try:
        candidates = [p for p in base.glob(f"{_WORK_PREFIX}*") if p.is_dir() and not p.is_symlink()]
    except OSError:
        return 0
    now = time.time()
    for path in candidates:
        try:
            if now - path.stat().st_mtime >= min_age:
                shutil.rmtree(path)
                removed += 1
        except OSError:
            continue
    return removed


def _remove_leftover(path: Path) -> None:
    """Önceki denemeden kalan hazırlık, yedek ya da başarısız klasörünü kaldırır."""
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir() or path.exists():
            shutil.rmtree(path)
    except OSError as error:
        raise update_delta.DeltaError(f"Eski güncelleme klasörü kaldırılamadı: {path}") from error


def prepare_delta_launch(
    plan: DeltaPlan,
    install_dir: Path,
    *,
    current_pid: int,
    download: Callable[[VerifiedAsset, Path], Path],
    work_dir: Path | None = None,
) -> PreparedLaunch:
    """Farkı hazırlık klasöründe doğrulayıp ayrık güncelleyici başlatma bilgisini hazırlar."""
    if (
        not isinstance(plan.from_version, str)
        or not _VERSION_RE.fullmatch(plan.from_version)
        or not isinstance(plan.to_version, str)
        or not _VERSION_RE.fullmatch(plan.to_version)
    ):
        raise update_delta.DeltaError("Fark planı sürümleri geçersiz.")
    for asset in (plan.manifest, plan.delta):
        if (
            not isinstance(asset.name, str)
            or "/" in asset.name
            or "\\" in asset.name
            or not _SAFE_ASSET_NAME_RE.fullmatch(asset.name)
        ):
            raise update_delta.DeltaError("Fark planı varlık adı geçersiz.")

    parent = install_dir.parent
    staging = parent / f".Artemis-staging-{plan.to_version}"
    backup = parent / f".Artemis-backup-{plan.from_version}"
    failed = parent / f".Artemis-failed-{plan.to_version}"
    for leftover in (staging, backup, failed):
        _remove_leftover(leftover)

    sweep_stale_work_dirs()
    try:
        resolved_work_dir = (
            work_dir if work_dir is not None else Path(tempfile.mkdtemp(prefix=_WORK_PREFIX))
        )
        resolved_work_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise update_delta.DeltaError("Çalışma klasörü oluşturulamadı.") from error
    try:
        return _prepare_in_work_dir(
            plan, install_dir, current_pid, download, resolved_work_dir, staging, backup, failed
        )
    except BaseException:
        # Hazırlık yarıda kalırsa kendi açtığımız geçici klasör bırakılmaz (U4).
        if work_dir is None:
            shutil.rmtree(resolved_work_dir, ignore_errors=True)
        raise


def _prepare_in_work_dir(
    plan: DeltaPlan,
    install_dir: Path,
    current_pid: int,
    download: Callable[[VerifiedAsset, Path], Path],
    resolved_work_dir: Path,
    staging: Path,
    backup: Path,
    failed: Path,
) -> PreparedLaunch:
    parent = install_dir.parent

    manifest_path = download(plan.manifest, resolved_work_dir)
    delta_path = download(plan.delta, resolved_work_dir)
    update_delta.stage_update(install_dir, delta_path, manifest_path, plan.from_version, staging)

    # Güncelleyici, değiştirdiği klasörün içinden çalıştırılmamalıdır.
    updater_source = install_dir / "artemis-updater.exe"
    updater_dest = resolved_work_dir / "artemis-updater.exe"
    try:
        shutil.copyfile(updater_source, updater_dest)
    except OSError as error:
        raise update_delta.DeltaError("Güncelleyici hazırlık klasörüne kopyalanamadı.") from error

    return PreparedLaunch(
        program=updater_dest,
        args=[
            "--install-dir",
            str(install_dir),
            "--staging-dir",
            str(staging),
            "--backup-dir",
            str(backup),
            "--failed-dir",
            str(failed),
            "--wait-pid",
            str(current_pid),
            "--new-version",
            plan.to_version,
            "--log",
            str(parent / ".Artemis-update.log"),
        ],
    )


def download_update(
    result: UpdateResult,
    dest_dir: Path | None = None,
    *,
    stream: StreamCallable | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    install_dir: Path | None | object = _AUTO,
    current_pid: int | None = None,
) -> Path | PreparedLaunch:
    """Fark paketi varsa delta hazırlığını dener; olmazsa tam kurucuya düşer."""
    if result.delta is not None:
        resolved_install_dir: Path | None
        if install_dir is _AUTO:
            resolved_install_dir = frozen_install_dir()
        elif isinstance(install_dir, Path):
            resolved_install_dir = install_dir
        else:
            resolved_install_dir = None

        if resolved_install_dir is not None:

            def _download(asset: VerifiedAsset, dest: Path) -> Path:
                return update_check.download_verified_asset(
                    asset.url,
                    asset.name,
                    asset.size,
                    asset.sha256,
                    dest,
                    stream=stream,
                    progress=progress,
                    cancelled=cancelled,
                )

            pid = os.getpid() if current_pid is None else current_pid
            try:
                return prepare_delta_launch(
                    result.delta,
                    resolved_install_dir,
                    current_pid=pid,
                    download=_download,
                    work_dir=dest_dir,
                )
            except (update_delta.DeltaError, UpdateDownloadError) as exc:
                if cancelled is not None and cancelled():
                    raise UpdateDownloadError("İndirme iptal edildi.") from exc

    return update_check.download_installer(
        result,
        dest_dir,
        stream=stream,
        progress=progress,
        cancelled=cancelled,
    )
