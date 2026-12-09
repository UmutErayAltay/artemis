"""Fark güncellemesi çekirdeği için birim testleri (ADR 0094)."""

from __future__ import annotations

import json
import shutil
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from artemis import update_delta
from artemis.update_delta import (
    DELTA_FILES_PREFIX,
    DELTA_INFO_NAME,
    DeltaError,
    build_delta,
    build_manifest,
    load_manifest,
    manifest_tree_digest,
    rollback_install,
    stage_update,
    swap_install,
)

_OLD_FILES: dict[str, str] = {
    "Artemis.exe": "eski-exe",
    "_internal/a.pyd": "eski-a",
    "_internal/lib/b.dll": "ayni-dll",
    "_internal/old.txt": "kaldirilacak",
    "_internal/legacy/deep.txt": "derin-eski",
}
_NEW_FILES: dict[str, str] = {
    "Artemis.exe": "yeni-exe",
    "_internal/a.pyd": "yeni-a",
    "_internal/lib/b.dll": "ayni-dll",
    "_internal/new.txt": "yeni-dosya",
}


def _path_under(root: Path, rel: str) -> Path:
    return root.joinpath(*rel.split("/"))


def _write_tree(root: Path, files: Mapping[str, str]) -> None:
    for rel, content in files.items():
        path = _path_under(root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _read_tree(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            result[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return result


def _files_of(manifest: Mapping[str, object]) -> dict[str, str]:
    return cast(dict[str, str], manifest["files"])


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _read_delta_info(delta_zip: Path) -> dict[str, object]:
    with zipfile.ZipFile(delta_zip, "r") as archive:
        parsed = json.loads(archive.read(DELTA_INFO_NAME))
    return cast(dict[str, object], parsed)


def _changed_payloads(new_root: Path, info: Mapping[str, object]) -> dict[str, bytes]:
    changed = cast(dict[str, str], info["changed"])
    return {rel: _path_under(new_root, rel).read_bytes() for rel in changed}


def _write_custom_delta(
    path: Path,
    info: Mapping[str, object],
    payloads: Mapping[str, bytes],
    extra_members: Mapping[str, bytes] | None = None,
) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(DELTA_INFO_NAME, json.dumps(info, sort_keys=True).encode("utf-8"))
        for rel, content in payloads.items():
            archive.writestr(DELTA_FILES_PREFIX + rel, content)
        for name, content in (extra_members or {}).items():
            archive.writestr(name, content)


def _setup(
    tmp_path: Path,
) -> tuple[Path, Path, Path, dict[str, object], dict[str, object], Path]:
    """Eski kurulum, yeni ağaç ve geçerli bir fark paketi hazırlar."""
    old_root = tmp_path / "old-root"
    _write_tree(old_root, _OLD_FILES)
    old_manifest = build_manifest(old_root, "1.0.0")

    install_dir = tmp_path / "install"
    # Inno Setup dosyası manifest dışında kalır; kopyada olduğu gibi korunmalıdır.
    _write_tree(install_dir, {**_OLD_FILES, "unins000.dat": "yonetilmeyen-dosya"})

    new_root = tmp_path / "new-root"
    _write_tree(new_root, _NEW_FILES)
    new_manifest = build_manifest(new_root, "1.1.0")
    new_manifest_path = tmp_path / "new-manifest.json"
    _write_json(new_manifest_path, new_manifest)
    delta_zip = tmp_path / "delta.zip"
    build_delta(new_root, new_manifest, old_manifest, delta_zip)
    return install_dir, new_root, delta_zip, old_manifest, new_manifest, new_manifest_path


def test_build_manifest_deterministic_and_load_round_trip(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    _write_tree(root, {"b.txt": "b", "_internal/a.txt": "a", "Artemis.exe": "exe"})

    first = build_manifest(root, "1.2.3")
    second = build_manifest(root, "1.2.3")

    assert first == second
    files = _files_of(first)
    assert list(files) == sorted(files)
    assert first["tree_sha256"] == manifest_tree_digest(files)

    manifest_path = tmp_path / "manifest.json"
    _write_json(manifest_path, first)
    loaded = load_manifest(manifest_path)
    assert loaded == first
    assert list(_files_of(loaded)) == sorted(_files_of(loaded))


def test_build_manifest_rejects_symlink(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    _write_tree(root, {"real.txt": "x"})
    try:
        (root / "link.txt").symlink_to(root / "real.txt")
    except OSError:
        pytest.skip("Bu platformda sembolik bağlantı oluşturulamıyor.")

    with pytest.raises(DeltaError):
        build_manifest(root, "1.0.0")


@pytest.mark.parametrize(
    "case",
    [
        "bad_format",
        "bad_version",
        "bad_sha",
        "dotdot",
        "absolute",
        "drive",
        "backslash",
        "wrong_tree",
    ],
)
def test_load_manifest_rejects_invalid(case: str, tmp_path: Path) -> None:
    root = tmp_path / "tree"
    _write_tree(root, {"Artemis.exe": "x", "_internal/a.txt": "y"})
    manifest = build_manifest(root, "1.2.3")
    files = _files_of(manifest)

    if case == "bad_format":
        manifest["format"] = 2
    elif case == "bad_version":
        manifest["version"] = "v1.2"
    elif case == "bad_sha":
        files["Artemis.exe"] = "not-a-sha256"
    elif case == "dotdot":
        files["../x"] = "0" * 64
    elif case == "absolute":
        files["/abs"] = "0" * 64
    elif case == "drive":
        files["C:x"] = "0" * 64
    elif case == "backslash":
        files["a\\b"] = "0" * 64
    elif case == "wrong_tree":
        manifest["tree_sha256"] = "0" * 64

    manifest_path = tmp_path / "manifest.json"
    _write_json(manifest_path, manifest)
    with pytest.raises(DeltaError):
        load_manifest(manifest_path)


def test_build_delta_contents_and_determinism(tmp_path: Path) -> None:
    _install_dir, new_root, delta_zip, old_manifest, new_manifest, _manifest_path = _setup(tmp_path)
    info = _read_delta_info(delta_zip)
    new_files = _files_of(new_manifest)
    old_files = _files_of(old_manifest)
    expected_changed = {
        rel: new_files[rel] for rel in sorted(new_files) if old_files.get(rel) != new_files[rel]
    }

    assert info["format"] == 1
    assert info["from_version"] == "1.0.0"
    assert info["to_version"] == "1.1.0"
    assert info["changed"] == expected_changed
    assert info["removed"] == ["_internal/legacy/deep.txt", "_internal/old.txt"]
    assert info["to_tree_sha256"] == new_manifest["tree_sha256"]

    with zipfile.ZipFile(delta_zip, "r") as archive:
        names = archive.namelist()
        for rel in expected_changed:
            payload = archive.read(DELTA_FILES_PREFIX + rel)
            assert payload == _path_under(new_root, rel).read_bytes()
    expected_names = {DELTA_INFO_NAME}
    expected_names.update(DELTA_FILES_PREFIX + rel for rel in expected_changed)
    assert set(names) == expected_names
    assert DELTA_FILES_PREFIX + "_internal/lib/b.dll" not in names

    second_zip = tmp_path / "delta-2.zip"
    returned = build_delta(new_root, new_manifest, old_manifest, second_zip)
    assert returned == info
    assert second_zip.read_bytes() == delta_zip.read_bytes()


def test_build_delta_rejects_tampered_new_tree(tmp_path: Path) -> None:
    _install_dir, new_root, _delta_zip, old_manifest, new_manifest, _manifest_path = _setup(
        tmp_path
    )
    _path_under(new_root, "Artemis.exe").write_text("sonradan-degisti", encoding="utf-8")
    out_zip = tmp_path / "bad-delta.zip"

    with pytest.raises(DeltaError):
        build_delta(new_root, new_manifest, old_manifest, out_zip)
    assert not out_zip.exists()


def test_stage_update_happy_path(tmp_path: Path) -> None:
    install_dir, _new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(
        tmp_path
    )
    before = _read_tree(install_dir)
    staging_dir = tmp_path / "staging"

    result = stage_update(install_dir, delta_zip, manifest_path, "1.0.0", staging_dir)

    assert result == staging_dir
    expected = {**_NEW_FILES, "unins000.dat": "yonetilmeyen-dosya"}
    assert _read_tree(staging_dir) == expected
    assert not _path_under(staging_dir, "_internal/legacy").exists()
    assert _read_tree(install_dir) == before
    assert not [path for path in tmp_path.iterdir() if path.name.startswith("tmp")]


def test_stage_update_rejects_wrong_current_version(tmp_path: Path) -> None:
    install_dir, _new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(
        tmp_path
    )
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError, match="başka sürüm için"):
        stage_update(install_dir, delta_zip, manifest_path, "9.9.9", staging_dir)
    assert not staging_dir.exists()


def test_stage_update_rejects_downgrade(tmp_path: Path) -> None:
    install_dir, new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(tmp_path)
    info = _read_delta_info(delta_zip)
    info["from_version"] = "2.0.0"
    custom_zip = tmp_path / "custom.zip"
    _write_custom_delta(custom_zip, info, _changed_payloads(new_root, info))
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, custom_zip, manifest_path, "2.0.0", staging_dir)
    assert not staging_dir.exists()


def test_stage_update_rejects_to_version_mismatch(tmp_path: Path) -> None:
    install_dir, new_root, delta_zip, _old_manifest, _new_manifest, _manifest_path = _setup(
        tmp_path
    )
    other_manifest = build_manifest(new_root, "1.2.0")
    other_path = tmp_path / "other-manifest.json"
    _write_json(other_path, other_manifest)
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, delta_zip, other_path, "1.0.0", staging_dir)
    assert not staging_dir.exists()


def test_stage_update_rejects_tampered_file_and_removes_staging(tmp_path: Path) -> None:
    install_dir, new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(tmp_path)
    info = _read_delta_info(delta_zip)
    payloads = _changed_payloads(new_root, info)
    payloads["Artemis.exe"] = b"bozuk-icerik"
    custom_zip = tmp_path / "custom.zip"
    _write_custom_delta(custom_zip, info, payloads)
    before = _read_tree(install_dir)
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, custom_zip, manifest_path, "1.0.0", staging_dir)
    assert not staging_dir.exists()
    assert _read_tree(install_dir) == before


def test_stage_update_rejects_missing_changed_member(tmp_path: Path) -> None:
    install_dir, new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(tmp_path)
    info = _read_delta_info(delta_zip)
    payloads = _changed_payloads(new_root, info)
    payloads.pop("Artemis.exe")
    custom_zip = tmp_path / "custom.zip"
    _write_custom_delta(custom_zip, info, payloads)
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, custom_zip, manifest_path, "1.0.0", staging_dir)
    assert not staging_dir.exists()


def test_stage_update_rejects_zip_slip_member(tmp_path: Path) -> None:
    install_dir, new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(tmp_path)
    info = _read_delta_info(delta_zip)
    custom_zip = tmp_path / "custom.zip"
    _write_custom_delta(
        custom_zip,
        info,
        _changed_payloads(new_root, info),
        {"../evil.txt": b"evil"},
    )
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, custom_zip, manifest_path, "1.0.0", staging_dir)
    assert not staging_dir.exists()
    assert not (tmp_path / "evil.txt").exists()


def test_stage_update_rejects_corrupt_zip(tmp_path: Path) -> None:
    install_dir, _new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(
        tmp_path
    )
    delta_zip.write_bytes(b"bu bir zip degil")
    staging_dir = tmp_path / "staging"

    with pytest.raises(DeltaError):
        stage_update(install_dir, delta_zip, manifest_path, "1.0.0", staging_dir)
    assert not staging_dir.exists()


def test_stage_update_rejects_existing_staging_and_keeps_it(tmp_path: Path) -> None:
    install_dir, _new_root, delta_zip, _old_manifest, _new_manifest, manifest_path = _setup(
        tmp_path
    )
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    (staging_dir / "keep.txt").write_text("dokunma", encoding="utf-8")

    with pytest.raises(DeltaError):
        stage_update(install_dir, delta_zip, manifest_path, "1.0.0", staging_dir)
    assert (staging_dir / "keep.txt").read_text(encoding="utf-8") == "dokunma"


def test_swap_and_rollback_restore_original(tmp_path: Path) -> None:
    install_dir = tmp_path / "install"
    staging_dir = tmp_path / "staging"
    backup_dir = tmp_path / "backup"
    failed_dir = tmp_path / "failed"
    _write_tree(install_dir, _OLD_FILES)
    _write_tree(staging_dir, _NEW_FILES)

    swap_install(install_dir, staging_dir, backup_dir)
    assert _read_tree(install_dir) == _NEW_FILES
    assert _read_tree(backup_dir) == _OLD_FILES
    assert not staging_dir.exists()

    _path_under(install_dir, "Artemis.exe").write_text("bozuk", encoding="utf-8")
    broken = {**_NEW_FILES, "Artemis.exe": "bozuk"}
    rollback_install(install_dir, backup_dir, failed_dir)

    assert _read_tree(install_dir) == _OLD_FILES
    assert _read_tree(failed_dir) == broken
    assert not backup_dir.exists()


def test_swap_install_rejects_existing_backup(tmp_path: Path) -> None:
    install_dir = tmp_path / "install"
    staging_dir = tmp_path / "staging"
    backup_dir = tmp_path / "backup"
    _write_tree(install_dir, _OLD_FILES)
    _write_tree(staging_dir, _NEW_FILES)
    backup_dir.mkdir()
    (backup_dir / "keep.txt").write_text("dokunma", encoding="utf-8")

    with pytest.raises(DeltaError):
        swap_install(install_dir, staging_dir, backup_dir)
    assert _read_tree(install_dir) == _OLD_FILES
    assert _read_tree(staging_dir) == _NEW_FILES
    assert (backup_dir / "keep.txt").read_text(encoding="utf-8") == "dokunma"


def test_stage_update_prunes_stray_internal_files(tmp_path: Path) -> None:
    """`_internal` altında manifestte olmayan artık dosya hazırlık klasöründe kalmaz."""
    old_root = tmp_path / "old"
    new_root = tmp_path / "new"
    for root in (old_root, new_root):
        (root / "_internal").mkdir(parents=True)
        (root / "Artemis.exe").write_bytes(b"exe-" + root.name.encode())
        (root / "_internal" / "core.pyd").write_bytes(b"core")
    old_manifest = update_delta.build_manifest(old_root, "1.0.0")
    new_manifest = update_delta.build_manifest(new_root, "1.0.1")
    install = tmp_path / "install"
    shutil.copytree(old_root, install)
    (install / "_internal" / "stale.dist-info").mkdir()
    (install / "_internal" / "stale.dist-info" / "METADATA").write_text("x", encoding="utf-8")
    (install / "unins000.dat").write_bytes(b"inno")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(new_manifest), encoding="utf-8")
    delta = tmp_path / "delta.zip"
    update_delta.build_delta(new_root, new_manifest, old_manifest, delta)
    staging = update_delta.stage_update(install, delta, manifest_path, "1.0.0", tmp_path / "stage")
    assert not (staging / "_internal" / "stale.dist-info").exists()
    assert (staging / "unins000.dat").read_bytes() == b"inno"
    assert (staging / "Artemis.exe").read_bytes() == b"exe-new"


def test_make_update_assets_script_builds_manifest_and_delta(tmp_path: Path) -> None:
    """CI betiği manifesti yazar, yalnız eski sürümler için fark paketi üretir."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "make_update_assets",
        Path(__file__).resolve().parent.parent / "scripts/make_update_assets.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    old_root, new_root = tmp_path / "old", tmp_path / "new"
    for root, body in ((old_root, b"a"), (new_root, b"b")):
        (root / "_internal").mkdir(parents=True)
        (root / "Artemis.exe").write_bytes(body)
        (root / "_internal" / "same.pyd").write_bytes(b"same")
    old_path = tmp_path / "old.json"
    old_path.write_text(
        json.dumps(update_delta.build_manifest(old_root, "1.0.0")), encoding="utf-8"
    )
    newer_path = tmp_path / "newer.json"
    newer_path.write_text(
        json.dumps(update_delta.build_manifest(old_root, "2.0.0")), encoding="utf-8"
    )
    out = tmp_path / "out"
    assert module.main([str(new_root), str(out), "1.1.0", str(old_path), str(newer_path)]) == 0
    assert update_delta.load_manifest(out / "Artemis-Manifest-1.1.0.json")["version"] == "1.1.0"
    assert sorted(p.name for p in out.glob("Artemis-Delta-*")) == [
        "Artemis-Delta-1.0.0-to-1.1.0.zip"
    ]
