"""Dosya tabanlı fark güncellemesi (ADR 0094): manifest, fark paketi ve hazırlık.

Bu modül bağımsız güncelleyiciye de gireceği için yalnız standart kütüphane kullanır;
arşiv açma kuralları paylaşılan `safe_archive` yardımcısıyla uygulanır.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from collections.abc import Mapping
from pathlib import Path

from artemis.safe_archive import safe_extract_zip

MANIFEST_FORMAT: int = 1
DELTA_FORMAT: int = 1
MAX_DELTA_ENTRIES: int = 20_000
MAX_DELTA_BYTES: int = 1_500_000_000
DELTA_INFO_NAME: str = "delta.json"
DELTA_FILES_PREFIX: str = "files/"
APP_OWNED_DIR: str = "_internal"

_VERSION_RE: re.Pattern[str] = re.compile(r"^\d+(\.\d+)*$")
_SHA256_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_RE: re.Pattern[str] = re.compile(r"^[A-Za-z]:")


class DeltaError(Exception):
    """Fark paketi uygulanamadı; çağıran tam kurucuya düşer."""


def sha256_file(path: Path) -> str:
    """Dosyanın SHA-256 özetini küçük harfli onaltılık dizgi olarak döndürür."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest_tree_digest(files: Mapping[str, str]) -> str:
    """Sıralı (göreli yol, özet) çiftleri üzerinden ağaç özetini hesaplar."""
    outer = hashlib.sha256()
    for rel in sorted(files):
        outer.update(f"{rel}\x00{files[rel]}\n".encode())
    return outer.hexdigest()


def _require_version(value: object, message: str) -> str:
    if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
        raise DeltaError(f"{message}: {value!r}")
    return value


def _version_tuple(version: str) -> tuple[int, ...]:
    _require_version(version, "Sürüm geçersiz")
    return tuple(int(part) for part in version.split("."))


def _validate_rel_path(value: object) -> str:
    """Manifest yolunun işlem hedefi dışında bir yere çıkamayacağını doğrular."""
    if not isinstance(value, str):
        raise DeltaError(f"Güvensiz göreli yol reddedildi: {value!r}")
    if (
        not value
        or "\x00" in value
        or "\\" in value
        or value.startswith("/")
        or _DRIVE_RE.match(value)
    ):
        raise DeltaError(f"Güvensiz göreli yol reddedildi: {value!r}")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise DeltaError(f"Güvensiz göreli yol reddedildi: {value!r}")
    return value


def _path_under(root: Path, rel: str) -> Path:
    return root.joinpath(*rel.split("/"))


def _suppress_rmtree_error(*_args: object) -> None:
    """Temizlik hatalarını yok sayar; asıl hata üst katmanda raporlanır."""


def _rmtree_ignore_errors(path: Path) -> None:
    """Yalnız temizlik sırasında oluşan OSError'ları bastırır."""
    with contextlib.suppress(OSError):
        shutil.rmtree(path, onexc=_suppress_rmtree_error)


def _manifest_files(data: Mapping[str, object], label: str) -> dict[str, str]:
    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        raise DeltaError(f"{label} içindeki files bir sözlük olmalı.")
    files: dict[str, str] = {}
    for rel_value, sha_value in raw_files.items():
        rel = _validate_rel_path(rel_value)
        if not isinstance(sha_value, str) or not _SHA256_RE.fullmatch(sha_value):
            raise DeltaError(f"{label} içinde geçersiz SHA-256 özeti var: {rel}")
        files[rel] = sha_value
    return {rel: files[rel] for rel in sorted(files)}


def _manifest_version(data: Mapping[str, object], label: str) -> str:
    return _require_version(data.get("version"), f"{label} sürümü geçersiz")


def _manifest_tree_sha256(data: Mapping[str, object], files: Mapping[str, str], label: str) -> str:
    value = data.get("tree_sha256")
    if value is None:
        return manifest_tree_digest(files)
    if not isinstance(value, str):
        raise DeltaError(f"{label} ağaç özeti geçersiz.")
    return value


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    return info


def build_manifest(root: Path, version: str) -> dict[str, object]:
    """Kök altındaki düzenli dosyaların sıralı manifestini üretir."""
    _require_version(version, "Manifest sürümü geçersiz")
    if not root.is_dir():
        raise DeltaError(f"Manifest kökü bulunamadı: {root}")
    try:
        entries = sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix())
    except OSError as error:
        raise DeltaError("Manifest kökü taranamadı.") from error

    files: dict[str, str] = {}
    for path in entries:
        # Bağlantılar hedefe göre değişebileceği için manifest kabul etmez.
        if path.is_symlink():
            raise DeltaError(f"Sembolik bağlantı desteklenmiyor: {path}")
        if not path.is_file():
            continue
        rel = _validate_rel_path(path.relative_to(root).as_posix())
        try:
            files[rel] = sha256_file(path)
        except OSError as error:
            raise DeltaError(f"Dosya özeti hesaplanamadı: {rel}") from error
    sorted_files = {rel: files[rel] for rel in sorted(files)}
    return {
        "format": MANIFEST_FORMAT,
        "version": version,
        "files": sorted_files,
        "tree_sha256": manifest_tree_digest(sorted_files),
    }


def load_manifest(path: Path) -> dict[str, object]:
    """Manifesti okur ve bütün alanları doğrulamadan kabul etmez."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise DeltaError("Manifest metni UTF-8 olarak okunamadı.") from error
    except OSError as error:
        raise DeltaError(f"Manifest okunamadı: {path}") from error
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as error:
        raise DeltaError("Manifest JSON biçiminde değil.") from error
    if not isinstance(parsed, dict):
        raise DeltaError("Manifest kökü bir nesne olmalı.")

    format_value = parsed.get("format")
    if (
        isinstance(format_value, bool)
        or not isinstance(format_value, int)
        or format_value != MANIFEST_FORMAT
    ):
        raise DeltaError("Manifest biçimi desteklenmiyor.")
    version = _require_version(parsed.get("version"), "Manifest sürümü geçersiz")
    files = _manifest_files(parsed, "Manifest")
    tree_value = parsed.get("tree_sha256")
    if not isinstance(tree_value, str) or tree_value != manifest_tree_digest(files):
        raise DeltaError("Manifest ağaç özeti dosyalarla uyuşmuyor.")
    sorted_files = {rel: files[rel] for rel in sorted(files)}
    return {
        "format": MANIFEST_FORMAT,
        "version": version,
        "files": sorted_files,
        "tree_sha256": tree_value,
    }


def build_delta(
    new_root: Path,
    new_manifest: Mapping[str, object],
    old_manifest: Mapping[str, object],
    out_zip: Path,
) -> dict[str, object]:
    """İki manifest arasındaki farkı deterministik bir zip paketi olarak yazar."""
    new_files = _manifest_files(new_manifest, "Yeni manifest")
    old_files = _manifest_files(old_manifest, "Eski manifest")
    new_version = _manifest_version(new_manifest, "Yeni manifest")
    old_version = _manifest_version(old_manifest, "Eski manifest")
    new_tree_sha256 = _manifest_tree_sha256(new_manifest, new_files, "Yeni manifest")

    changed_rels = sorted(rel for rel, sha in new_files.items() if old_files.get(rel) != sha)
    removed = sorted(rel for rel in old_files if rel not in new_files)
    changed = {rel: new_files[rel] for rel in changed_rels}

    # Paketi yazmadan önce doğrulamak, paket yarımken hatayı gizlemez.
    for rel in changed_rels:
        source = _path_under(new_root, rel)
        if source.is_symlink() or not source.is_file():
            raise DeltaError(f"Değişen dosya yeni ağaçta bulunamadı: {rel}")
        try:
            actual_sha = sha256_file(source)
        except OSError as error:
            raise DeltaError(f"Değişen dosyanın özeti okunamadı: {rel}") from error
        if actual_sha != changed[rel]:
            raise DeltaError(f"Değişen dosyanın özeti manifestle uyuşmuyor: {rel}")

    info: dict[str, object] = {
        "format": DELTA_FORMAT,
        "from_version": old_version,
        "to_version": new_version,
        "changed": changed,
        "removed": removed,
        "to_tree_sha256": new_tree_sha256,
    }
    payload = json.dumps(info, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    try:
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(_zip_info(DELTA_INFO_NAME), payload)
            for rel in changed_rels:
                source = _path_under(new_root, rel)
                member_info = _zip_info(DELTA_FILES_PREFIX + rel)
                with (
                    source.open("rb") as source_stream,
                    archive.open(member_info, mode="w") as destination,
                ):
                    shutil.copyfileobj(source_stream, destination, length=64 * 1024)
    except OSError as error:
        raise DeltaError("Fark paketi yazılamadı.") from error
    return info


def _load_delta_info(delta_zip: Path) -> dict[str, object]:
    try:
        with zipfile.ZipFile(delta_zip, "r") as archive:
            raw = archive.read(DELTA_INFO_NAME)
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise DeltaError("Fark paketi okunamadı veya delta.json eksik.") from error
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DeltaError("Fark paketi meta verisi bozuk.") from error
    if not isinstance(parsed, dict):
        raise DeltaError("Fark paketi meta verisi bir nesne olmalı.")
    info: dict[str, object] = {}
    for key, value in parsed.items():
        if not isinstance(key, str):
            raise DeltaError("Fark paketi meta verisinde geçersiz anahtar var.")
        info[key] = value
    return info


def _validate_delta_info(
    info: Mapping[str, object],
    *,
    current_version: str,
    new_version: str,
    new_tree_sha256: str,
    new_files: Mapping[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Pakete güvenmeden önce sürüm ve özet uyumunu denetler."""
    format_value = info.get("format")
    if (
        isinstance(format_value, bool)
        or not isinstance(format_value, int)
        or format_value != DELTA_FORMAT
    ):
        raise DeltaError("Fark paketi biçimi desteklenmiyor.")
    from_version = _require_version(
        info.get("from_version"), "Fark paketinin kaynak sürümü geçersiz"
    )
    if from_version != current_version:
        raise DeltaError("Fark paketi başka sürüm için hazırlanmış; mevcut sürümle eşleşmiyor.")
    to_version = _require_version(info.get("to_version"), "Fark paketinin hedef sürümü geçersiz")
    if to_version != new_version:
        raise DeltaError("Fark paketi hedef sürümü yeni manifestle uyuşmuyor.")
    if _version_tuple(to_version) <= _version_tuple(from_version):
        raise DeltaError("Fark paketi bir yükseltme değil; aynı veya eski sürüm reddedilir.")
    to_tree_sha256 = info.get("to_tree_sha256")
    if not isinstance(to_tree_sha256, str) or to_tree_sha256 != new_tree_sha256:
        raise DeltaError("Fark paketi ağaç özeti yeni manifestle uyuşmuyor.")

    changed_raw = info.get("changed")
    if not isinstance(changed_raw, dict):
        raise DeltaError("Fark paketindeki changed bir sözlük olmalı.")
    changed: dict[str, str] = {}
    for rel_value, sha_value in changed_raw.items():
        rel = _validate_rel_path(rel_value)
        if not isinstance(sha_value, str) or not _SHA256_RE.fullmatch(sha_value):
            raise DeltaError(f"Fark paketinde geçersiz SHA-256 özeti var: {rel}")
        if new_files.get(rel) != sha_value:
            raise DeltaError(f"Fark paketindeki özet yeni manifestle uyuşmuyor: {rel}")
        changed[rel] = sha_value

    removed_raw = info.get("removed")
    if not isinstance(removed_raw, list):
        raise DeltaError("Fark paketindeki removed bir liste olmalı.")
    removed: list[str] = []
    for value in removed_raw:
        rel = _validate_rel_path(value)
        if rel in new_files:
            raise DeltaError(f"Kaldırılması istenen dosya yeni ağaçta da var: {rel}")
        removed.append(rel)
    return changed, removed


def stage_update(
    install_dir: Path,
    delta_zip: Path,
    new_manifest_path: Path,
    current_version: str,
    staging_dir: Path,
) -> Path:
    """Mevcut kurulumun kopyasına farkı uygular ve yeni ağacı doğrular."""
    new_manifest = load_manifest(new_manifest_path)
    new_files = _manifest_files(new_manifest, "Yeni manifest")
    new_version = _manifest_version(new_manifest, "Yeni manifest")
    new_tree_sha256 = _manifest_tree_sha256(new_manifest, new_files, "Yeni manifest")
    info = _load_delta_info(delta_zip)
    changed, removed = _validate_delta_info(
        info,
        current_version=current_version,
        new_version=new_version,
        new_tree_sha256=new_tree_sha256,
        new_files=new_files,
    )
    if staging_dir.exists() or staging_dir.is_symlink():
        raise DeltaError(f"Hazırlık klasörü zaten var: {staging_dir}")

    tmp_dir: Path | None = None
    try:
        try:
            shutil.copytree(install_dir, staging_dir, symlinks=False)
        except OSError as error:
            raise DeltaError("Mevcut kurulum hazırlık klasörüne kopyalanamadı.") from error
        tmp_dir = Path(tempfile.mkdtemp(dir=staging_dir.parent))
        try:
            safe_extract_zip(
                delta_zip,
                tmp_dir,
                max_total_bytes=MAX_DELTA_BYTES,
                max_entries=MAX_DELTA_ENTRIES,
            )
        except ValueError as error:
            raise DeltaError("Fark paketi güvenli biçimde açılamadı.") from error
        except zipfile.BadZipFile as error:
            raise DeltaError("Fark paketi okunamadı.") from error
        except OSError as error:
            raise DeltaError("Fark paketi açılamadı.") from error

        try:
            extracted_root = tmp_dir / DELTA_FILES_PREFIX.rstrip("/")
            for rel in sorted(changed):
                source = _path_under(extracted_root, rel)
                target = _path_under(staging_dir, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            for rel in removed:
                target = _path_under(staging_dir, rel)
                with contextlib.suppress(FileNotFoundError):
                    target.unlink()
            # Boş kalan üst klasörler, silinen dosyayla birlikte temizlenmelidir.
            for rel in removed:
                parent = _path_under(staging_dir, rel).parent
                while parent != staging_dir and parent.is_relative_to(staging_dir):
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
            # `_internal` yalnız uygulamanındır (kurucudaki [InstallDelete] gibi): manifestte
            # olmayan artık dosya (eski .dist-info, kaldırılmış modül) yeni ağaçta kalmamalı.
            internal = staging_dir / APP_OWNED_DIR
            if internal.is_dir():
                for path in sorted(internal.rglob("*"), reverse=True):
                    rel = path.relative_to(staging_dir).as_posix()
                    if path.is_file() and rel not in new_files:
                        path.unlink()
                    elif path.is_dir() and not any(path.iterdir()):
                        path.rmdir()
        except OSError as error:
            raise DeltaError("Fark dosyaları hazırlık klasörüne uygulanamadı.") from error

        # Son doğrulama, paket içeriği eksik veya bozuksa kurulumu korumalıdır.
        for rel, expected_sha in new_files.items():
            target = _path_under(staging_dir, rel)
            if target.is_symlink() or not target.is_file():
                raise DeltaError(f"Yeni ağaç dosyası eksik: {rel}")
            try:
                actual_sha = sha256_file(target)
            except OSError as error:
                raise DeltaError(f"Yeni ağaç dosyası okunamadı: {rel}") from error
            if actual_sha != expected_sha:
                raise DeltaError(f"Yeni ağaç dosya özeti uyuşmuyor: {rel}")
        for rel in removed:
            target = _path_under(staging_dir, rel)
            if target.exists() or target.is_symlink():
                raise DeltaError(f"Kaldırılan dosya hazırlık klasöründe kaldı: {rel}")
    except DeltaError:
        _rmtree_ignore_errors(staging_dir)
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        _rmtree_ignore_errors(staging_dir)
        raise DeltaError("Hazırlık klasörü doğrulanamadı.") from error
    finally:
        if tmp_dir is not None:
            _rmtree_ignore_errors(tmp_dir)
    return staging_dir


def swap_install(install_dir: Path, staging_dir: Path, backup_dir: Path) -> None:
    """Hazırlık klasörünü kurulumla değiştirir; hata olursa eski kurulumu geri koyar."""
    if backup_dir.exists() or backup_dir.is_symlink():
        raise DeltaError(f"Yedek klasörü zaten var: {backup_dir}")
    try:
        os.replace(install_dir, backup_dir)
    except OSError as error:
        raise DeltaError("Mevcut kurulum yedeğe taşınamadı.") from error
    try:
        os.replace(staging_dir, install_dir)
    except OSError as error:
        with contextlib.suppress(OSError):
            os.replace(backup_dir, install_dir)
        raise DeltaError(
            "Hazırlık klasörü kuruluma taşınamadı; eski kurulum geri yüklenmeye çalışıldı."
        ) from error


def rollback_install(install_dir: Path, backup_dir: Path, failed_dir: Path) -> None:
    """Bozuk kurulumu ayırır ve yedekteki sağlam kurulumu yerine koyar."""
    try:
        os.replace(install_dir, failed_dir)
        os.replace(backup_dir, install_dir)
    except OSError as error:
        raise DeltaError("Yedek kurulum geri yüklenemedi.") from error
