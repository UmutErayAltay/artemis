"""Fark güncellemesi istemcisi testleri (ADR 0094 Faz 1).

Ağ, kayıt defteri ve gerçek süreçler kullanılmaz; ağaçlar ``tmp_path`` altında
kurulur, indirme sahte çağrılabilirler ile yapılır.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from artemis import delta_update_client, update_check, update_delta
from artemis.delta_update_client import (
    ASSET_URL_PREFIX,
    DeltaPlan,
    PreparedLaunch,
    VerifiedAsset,
    download_update,
    frozen_install_dir,
    normalize_version,
    pick_delta_plan,
    prepare_delta_launch,
)
from artemis.update_check import (
    StreamCallable,
    UpdateDownloadError,
    UpdateResult,
    download_verified_asset,
)


def _asset(
    name: str,
    *,
    size: int | bool = 100,
    digest: str = "sha256:" + "a" * 64,
    url: str | None = None,
) -> dict[str, object]:
    return {
        "name": name,
        "browser_download_url": url if url is not None else f"{ASSET_URL_PREFIX}{name}",
        "size": size,
        "digest": digest,
    }


def _plan_assets() -> list[dict[str, object]]:
    return [
        _asset("Artemis-Manifest-1.3.0.json", digest="sha256:" + "A" * 64),
        _asset(
            "Artemis-Delta-1.2.3-to-1.3.0.zip",
            size=200,
            digest="sha256:" + "b" * 64,
        ),
    ]


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v1.2.3", "1.2.3"),
        ("1.2", "1.2"),
        ("vv1.2", ""),
        ("1.x", ""),
        ("v", ""),
        ("", ""),
    ],
)
def test_normalize_version(tag: str, expected: str) -> None:
    assert normalize_version(tag) == expected


def test_pick_delta_plan_happy_path_with_v_tags() -> None:
    plan = pick_delta_plan(_plan_assets(), "v1.2.3", "v1.3.0")

    assert plan == DeltaPlan(
        from_version="1.2.3",
        to_version="1.3.0",
        manifest=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}Artemis-Manifest-1.3.0.json",
            name="Artemis-Manifest-1.3.0.json",
            size=100,
            sha256="a" * 64,
        ),
        delta=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}Artemis-Delta-1.2.3-to-1.3.0.zip",
            name="Artemis-Delta-1.2.3-to-1.3.0.zip",
            size=200,
            sha256="b" * 64,
        ),
    )


def test_pick_delta_plan_rejects_wrong_url_prefix() -> None:
    assets = _plan_assets()
    assets[0] = _asset(
        "Artemis-Manifest-1.3.0.json",
        url="https://example.com/Artemis-Manifest-1.3.0.json",
    )

    assert pick_delta_plan(assets, "1.2.3", "v1.3.0") is None


def test_pick_delta_plan_rejects_bad_digest() -> None:
    assets = _plan_assets()
    assets[1] = _asset("Artemis-Delta-1.2.3-to-1.3.0.zip", digest="sha256:1234")

    assert pick_delta_plan(assets, "1.2.3", "v1.3.0") is None


def test_pick_delta_plan_rejects_bool_size() -> None:
    assets = _plan_assets()
    assets[0] = _asset("Artemis-Manifest-1.3.0.json", size=True)

    assert pick_delta_plan(assets, "1.2.3", "v1.3.0") is None


def test_pick_delta_plan_missing_delta() -> None:
    assert pick_delta_plan(_plan_assets()[:1], "1.2.3", "v1.3.0") is None


def test_pick_delta_plan_not_newer() -> None:
    assert pick_delta_plan(_plan_assets(), "1.3.0", "v1.3.0") is None
    assert pick_delta_plan(_plan_assets(), "1.4.0", "v1.3.0") is None
    assert pick_delta_plan(_plan_assets(), "abc", "v1.3.0") is None
    assert pick_delta_plan(_plan_assets(), "1.2.3", "vX") is None


def _write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _build_tree(base: Path) -> tuple[Path, DeltaPlan, dict[str, Path], dict[str, object]]:
    install_dir = base / "install"
    new_root = base / "new-tree"
    _write_file(install_dir / "app.txt", b"old content")
    _write_file(install_dir / "veri.txt", b"same")
    _write_file(install_dir / "eski.txt", b"remove")
    _write_file(install_dir / "artemis-updater.exe", b"updater")
    _write_file(new_root / "app.txt", b"new content")
    _write_file(new_root / "veri.txt", b"same")
    _write_file(new_root / "yeni.txt", b"brand new")
    _write_file(new_root / "artemis-updater.exe", b"updater")

    old_manifest = update_delta.build_manifest(install_dir, "1.0.0")
    new_manifest = update_delta.build_manifest(new_root, "2.0.0")
    manifest_source = base / "kaynak" / "Artemis-Manifest-2.0.0.json"
    delta_source = base / "kaynak" / "Artemis-Delta-1.0.0-to-2.0.0.zip"
    manifest_source.parent.mkdir(parents=True, exist_ok=True)
    manifest_source.write_text(json.dumps(new_manifest, sort_keys=True), encoding="utf-8")
    update_delta.build_delta(new_root, new_manifest, old_manifest, delta_source)

    sources = {
        manifest_source.name: manifest_source,
        delta_source.name: delta_source,
    }
    plan = DeltaPlan(
        from_version="1.0.0",
        to_version="2.0.0",
        manifest=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}{manifest_source.name}",
            name=manifest_source.name,
            size=manifest_source.stat().st_size,
            sha256=update_delta.sha256_file(manifest_source),
        ),
        delta=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}{delta_source.name}",
            name=delta_source.name,
            size=delta_source.stat().st_size,
            sha256=update_delta.sha256_file(delta_source),
        ),
    )
    return install_dir, plan, sources, new_manifest


def _dummy_plan() -> DeltaPlan:
    manifest_name = "Artemis-Manifest-2.0.0.json"
    delta_name = "Artemis-Delta-1.0.0-to-2.0.0.zip"
    return DeltaPlan(
        from_version="1.0.0",
        to_version="2.0.0",
        manifest=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}{manifest_name}",
            name=manifest_name,
            size=100,
            sha256="a" * 64,
        ),
        delta=VerifiedAsset(
            url=f"{ASSET_URL_PREFIX}{delta_name}",
            name=delta_name,
            size=200,
            sha256="b" * 64,
        ),
    )


def _update_result(plan: DeltaPlan) -> UpdateResult:
    return UpdateResult(
        status="newer",
        latest="v2.0.0",
        url="https://github.com/UmutErayAltay/artemis/releases/tag/v2.0.0",
        message="Yeni sürüm var.",
        installer_url=f"{ASSET_URL_PREFIX}Artemis-Setup-2.0.0.exe",
        installer_name="Artemis-Setup-2.0.0.exe",
        installer_size=300,
        installer_sha256="c" * 64,
        delta=plan,
    )


def _recording_installer(
    calls: list[tuple[UpdateResult, Path | None]], outcome: Path
) -> Callable[..., Path]:
    def fake_installer(
        result: UpdateResult, dest_dir: Path | None = None, **_kwargs: object
    ) -> Path:
        calls.append((result, dest_dir))
        return outcome

    return fake_installer


def _failing_prepare(error: Exception) -> Callable[..., PreparedLaunch]:
    def prepare(*_args: object, **_kwargs: object) -> PreparedLaunch:
        raise error

    return prepare


def test_prepare_delta_launch_stages_and_copies_updater(tmp_path: Path) -> None:
    install_dir, plan, sources, new_manifest = _build_tree(tmp_path)
    staging = tmp_path / ".Artemis-staging-2.0.0"
    backup = tmp_path / ".Artemis-backup-1.0.0"
    failed = tmp_path / ".Artemis-failed-2.0.0"
    for leftover in (staging, backup, failed):
        _write_file(leftover / "junk.txt", b"junk")

    def fake_download(asset: VerifiedAsset, dest_dir: Path) -> Path:
        # Artık klasörler indirmelerden önce kaldırılmış olmalı.
        assert not staging.exists()
        assert not backup.exists()
        assert not failed.exists()
        dest_dir.mkdir(parents=True, exist_ok=True)
        destination = dest_dir / asset.name
        shutil.copyfile(sources[asset.name], destination)
        return destination

    work_dir = tmp_path / "work"
    launch = prepare_delta_launch(
        plan,
        install_dir,
        current_pid=4242,
        download=fake_download,
        work_dir=work_dir,
    )

    assert launch.program == work_dir / "artemis-updater.exe"
    assert launch.program.read_bytes() == b"updater"
    assert launch.args == [
        "--install-dir",
        str(install_dir),
        "--staging-dir",
        str(staging),
        "--backup-dir",
        str(backup),
        "--failed-dir",
        str(failed),
        "--wait-pid",
        "4242",
        "--new-version",
        "2.0.0",
        "--log",
        str(tmp_path / ".Artemis-update.log"),
    ]
    assert (staging / "app.txt").read_bytes() == b"new content"
    assert (staging / "yeni.txt").read_bytes() == b"brand new"
    assert not (staging / "eski.txt").exists()
    assert not (staging / "junk.txt").exists()
    assert not backup.exists()
    assert not failed.exists()
    staged_manifest = update_delta.build_manifest(staging, "2.0.0")
    assert staged_manifest["files"] == new_manifest["files"]
    assert staged_manifest["tree_sha256"] == new_manifest["tree_sha256"]


def test_frozen_install_dir_requires_updater(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(install_dir / "Artemis.exe"))

    assert frozen_install_dir() is None
    (install_dir / "artemis-updater.exe").write_bytes(b"updater")
    assert frozen_install_dir() == install_dir


def test_download_update_delta_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_dir, plan, sources, _new_manifest = _build_tree(tmp_path)

    def fake_verified(
        url: str,
        name: str,
        size: int,
        sha256: str,
        dest_dir: Path,
        **_kwargs: object,
    ) -> Path:
        assert url.startswith(ASSET_URL_PREFIX)
        assert url.endswith(name)
        assert size > 0
        assert len(sha256) == 64
        dest_dir.mkdir(parents=True, exist_ok=True)
        destination = dest_dir / name
        shutil.copyfile(sources[name], destination)
        return destination

    installer_calls: list[tuple[UpdateResult, Path | None]] = []
    monkeypatch.setattr(update_check, "download_verified_asset", fake_verified)
    monkeypatch.setattr(
        update_check,
        "download_installer",
        _recording_installer(installer_calls, tmp_path / "installer.exe"),
    )

    work_dir = tmp_path / "download-work"
    launch = download_update(
        _update_result(plan), work_dir, install_dir=install_dir, current_pid=1234
    )

    assert isinstance(launch, PreparedLaunch)
    assert launch.program == work_dir / "artemis-updater.exe"
    assert launch.program.is_file()
    assert launch.args[launch.args.index("--wait-pid") + 1] == "1234"
    staging = tmp_path / ".Artemis-staging-2.0.0"
    assert (staging / "app.txt").read_bytes() == b"new content"
    assert installer_calls == []


def test_download_update_delta_error_falls_back_to_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer_calls: list[tuple[UpdateResult, Path | None]] = []
    sentinel = tmp_path / "Artemis-Setup-2.0.0.exe"
    monkeypatch.setattr(
        delta_update_client,
        "prepare_delta_launch",
        _failing_prepare(update_delta.DeltaError("hazırlık başarısız")),
    )
    monkeypatch.setattr(
        update_check,
        "download_installer",
        _recording_installer(installer_calls, sentinel),
    )
    result = _update_result(_dummy_plan())
    dest_dir = tmp_path / "dl"

    outcome = download_update(result, dest_dir, install_dir=tmp_path / "install", current_pid=99)

    assert outcome == sentinel
    assert installer_calls == [(result, dest_dir)]


def test_download_update_non_cancellation_error_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer_calls: list[tuple[UpdateResult, Path | None]] = []
    sentinel = tmp_path / "Artemis-Setup-2.0.0.exe"
    monkeypatch.setattr(
        delta_update_client,
        "prepare_delta_launch",
        _failing_prepare(UpdateDownloadError("İndirme başarısız: bağlantı hatası.")),
    )
    monkeypatch.setattr(
        update_check,
        "download_installer",
        _recording_installer(installer_calls, sentinel),
    )
    result = _update_result(_dummy_plan())

    outcome = download_update(
        result,
        tmp_path / "dl",
        cancelled=lambda: False,
        install_dir=tmp_path / "install",
        current_pid=99,
    )

    assert outcome == sentinel
    assert len(installer_calls) == 1


def test_download_update_cancellation_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer_calls: list[tuple[UpdateResult, Path | None]] = []
    monkeypatch.setattr(
        delta_update_client,
        "prepare_delta_launch",
        _failing_prepare(UpdateDownloadError("İndirme iptal edildi.")),
    )
    monkeypatch.setattr(
        update_check,
        "download_installer",
        _recording_installer(installer_calls, tmp_path / "installer.exe"),
    )

    with pytest.raises(UpdateDownloadError) as exc_info:
        download_update(
            _update_result(_dummy_plan()),
            tmp_path / "dl",
            cancelled=lambda: True,
            install_dir=tmp_path / "install",
            current_pid=99,
        )

    assert str(exc_info.value) == "İndirme iptal edildi."
    assert installer_calls == []


def test_download_update_without_install_dir_goes_to_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer_calls: list[tuple[UpdateResult, Path | None]] = []
    sentinel = tmp_path / "Artemis-Setup-2.0.0.exe"
    monkeypatch.setattr(
        delta_update_client,
        "prepare_delta_launch",
        _failing_prepare(AssertionError("delta hazırlanmamalı")),
    )
    monkeypatch.setattr(
        update_check,
        "download_installer",
        _recording_installer(installer_calls, sentinel),
    )
    result = _update_result(_dummy_plan())
    dest_dir = tmp_path / "dl"

    outcome = download_update(result, dest_dir, install_dir=None)

    assert outcome == sentinel
    assert installer_calls == [(result, dest_dir)]


def _stream_of(data: bytes) -> StreamCallable:
    def stream(_url: str, _timeout: float) -> Iterable[bytes]:
        yield data

    return stream


def test_download_verified_asset_success(tmp_path: Path) -> None:
    data = b"delta-content"
    name = "Artemis-Delta-1.0.0-to-2.0.0.zip"
    dest_dir = tmp_path / "dl"
    progress_calls: list[tuple[int, int]] = []

    def progress(done: int, total: int) -> None:
        progress_calls.append((done, total))

    outcome = download_verified_asset(
        f"{ASSET_URL_PREFIX}{name}",
        name,
        len(data),
        hashlib.sha256(data).hexdigest(),
        dest_dir,
        stream=_stream_of(data),
        progress=progress,
    )

    assert outcome == dest_dir / name
    assert outcome.read_bytes() == data
    assert progress_calls == [(len(data), len(data))]
    assert not (dest_dir / f"{name}.part").exists()


def test_download_verified_asset_size_mismatch_removes_part(tmp_path: Path) -> None:
    data = b"delta-content"
    name = "Artemis-Delta-1.0.0-to-2.0.0.zip"
    dest_dir = tmp_path / "dl"

    with pytest.raises(UpdateDownloadError, match="boyut"):
        download_verified_asset(
            f"{ASSET_URL_PREFIX}{name}",
            name,
            len(data) + 10,
            hashlib.sha256(data).hexdigest(),
            dest_dir,
            stream=_stream_of(data),
        )

    assert not (dest_dir / f"{name}.part").exists()
    assert not (dest_dir / name).exists()


def test_download_verified_asset_sha_mismatch_removes_part(tmp_path: Path) -> None:
    data = b"delta-content"
    name = "Artemis-Delta-1.0.0-to-2.0.0.zip"
    dest_dir = tmp_path / "dl"

    with pytest.raises(UpdateDownloadError, match="SHA-256"):
        download_verified_asset(
            f"{ASSET_URL_PREFIX}{name}",
            name,
            len(data),
            "0" * 64,
            dest_dir,
            stream=_stream_of(data),
        )

    assert not (dest_dir / f"{name}.part").exists()
    assert not (dest_dir / name).exists()


def test_download_verified_asset_rejects_invalid_info(tmp_path: Path) -> None:
    data = b"data"
    digest = hashlib.sha256(data).hexdigest()
    valid_url = f"{ASSET_URL_PREFIX}file.bin"
    cases: list[tuple[str, str, int, str]] = [
        ("https://example.com/file.bin", "file.bin", len(data), digest),
        (valid_url, "../file.bin", len(data), digest),
        (valid_url, "file.bin", 0, digest),
        (valid_url, "file.bin", len(data), "not-hex"),
    ]

    for url, name, size, sha256 in cases:
        with pytest.raises(UpdateDownloadError) as exc_info:
            download_verified_asset(
                url, name, size, sha256, tmp_path / "dl", stream=_stream_of(data)
            )
        assert str(exc_info.value) == "Dosya bilgisi eksik."


def test_prepare_delta_launch_wraps_mkdtemp_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K13: mkdtemp OSError'u DeltaError olur (iş parçacığı ölmez)."""
    install_dir, plan, _sources, _manifest = _build_tree(tmp_path)

    def boom(**_kw: object) -> str:
        raise OSError("disk dolu")

    monkeypatch.setattr("artemis.delta_update_client.tempfile.mkdtemp", boom)
    with pytest.raises(update_delta.DeltaError, match="Çalışma klasörü"):
        prepare_delta_launch(
            plan, install_dir, current_pid=1, download=lambda *_a: tmp_path  # type: ignore[arg-type,return-value]
        )


def test_prepare_delta_launch_removes_own_temp_dir_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U4: hazırlık başarısız olursa kendi açtığı artemis-update-* klasörü silinir."""
    import tempfile as _tempfile

    install_dir, plan, _sources, _manifest = _build_tree(tmp_path)
    made = tmp_path / "artemis-update-x"
    monkeypatch.setattr(
        "artemis.delta_update_client.tempfile.mkdtemp",
        lambda **_kw: (made.mkdir(), str(made))[1],
    )
    monkeypatch.setattr(_tempfile, "tempdir", str(tmp_path / "bos"))

    def failing(_asset: VerifiedAsset, _dest: Path) -> Path:
        raise update_delta.DeltaError("indirilemedi")

    with pytest.raises(update_delta.DeltaError):
        prepare_delta_launch(plan, install_dir, current_pid=1, download=failing)
    assert not made.exists()


def test_sweep_stale_work_dirs_removes_only_old(tmp_path: Path) -> None:
    import os
    import time

    from artemis.delta_update_client import sweep_stale_work_dirs

    old = tmp_path / "artemis-update-old"
    new = tmp_path / "artemis-update-new"
    other = tmp_path / "baska"
    for d in (old, new, other):
        d.mkdir()
    past = time.time() - 3 * 86400
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert sweep_stale_work_dirs(tmp_path) == 1
    assert not old.exists() and new.exists() and other.exists()
