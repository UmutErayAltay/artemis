"""EMA yan süreç klasörünü sürüm adlı zip'e paketler ve pin manifesti uygular.

Kullanım:
  python scripts/package_ema_addon.py <kaynak> <hedef> <sürüm>
      [--release-tag <etiket>] [--pin <ema_pin.py>] [--write-manifest <manifest.json>]
  python scripts/package_ema_addon.py --apply-pin <manifest.json> <ema_pin.py>

`--write-manifest` verilirse sürüm, etiket ve SHA-256 özetleri JSON dosyasına yazılır.
`--apply-pin` bu JSON dosyasındaki sürüm, etiket ve özetleri doğrular ve `ema_pin.py`'ye uygular;
`--pin` ise doğrudan paketleme sırasında aynı alanları `ema_pin.py`'ye yazar (K9-5).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

_VERSION_RE = re.compile(r"^\d+(?:\.\d+)+(?:[a-zA-Z0-9._-]+)?$")
_RELEASE_TAG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_version(version: str) -> str:
    cleaned = version.strip().lstrip("vV")
    if not cleaned or cleaned == "0.0.0" or _VERSION_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Geçersiz EMA eklenti sürümü: {version!r}")
    return cleaned


def _validate_release_tag(tag: str) -> str:
    cleaned = tag.strip()
    if (
        not cleaned
        or _RELEASE_TAG_RE.fullmatch(cleaned) is None
        or ".." in cleaned
        or cleaned == "."
    ):
        raise ValueError(f"Geçersiz EMA sürüm etiketi: {tag!r}")
    return cleaned


def _validate_sha256(value: object, field_name: str) -> str:
    if not isinstance(value, str) or _SHA256_HEX_RE.fullmatch(value) is None:
        raise ValueError(f"Geçersiz {field_name} SHA-256 özeti: {value!r}")
    return value


def package(src: Path, dst_dir: Path, version: str) -> Path:
    if not version:
        raise ValueError("Sürüm boş olamaz.")
    files = sorted(p for p in src.rglob("*") if p.is_file())
    if not files:
        raise ValueError(f"Paketlenecek dosya yok: {src}")
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"Artemis-EMA-{version}.zip"
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, path.relative_to(src).as_posix())
    return dst


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _tree_digest(root: Path) -> str:
    # ema_pin.tree_digest ile aynı algoritma; betik uygulamayı içe aktarmaz.
    outer = hashlib.sha256()
    for rel, path in sorted(
        (p.relative_to(root).as_posix(), p) for p in root.rglob("*") if p.is_file()
    ):
        outer.update(f"{rel}\x00{_sha256(path)}\n".encode())
    return outer.hexdigest()


def compute_manifest(
    zip_path: Path,
    exe_path: Path,
    *,
    addon_version: str,
    release_tag: str | None = None,
) -> dict[str, str]:
    cleaned_version = _validate_version(addon_version)
    resolved_tag = _validate_release_tag(
        f"v{cleaned_version}" if release_tag is None else release_tag
    )
    # Ağaç özeti kaynak klasörden değil, kullanıcının açacağı zip'ten hesaplanır.
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp)
        tree = _tree_digest(Path(tmp))
    return {
        "addon_version": cleaned_version,
        "release_tag": resolved_tag,
        "zip_sha256": _validate_sha256(_sha256(zip_path), "zip_sha256"),
        "exe_sha256": _validate_sha256(_sha256(exe_path), "exe_sha256"),
        "tree_sha256": _validate_sha256(tree, "tree_sha256"),
    }


def _replace_pin_field(text: str, name: str, annotation: str, value: str, pin_file: Path) -> str:
    updated, count = re.subn(
        rf"^{name}: {re.escape(annotation)} = .*$",
        f'{name}: {annotation} = "{value}"',
        text,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError(f"{pin_file} içinde {name} satırı bulunamadı.")
    return updated


def apply_pin_manifest(manifest: dict[str, object], pin_file: Path) -> None:
    raw_version = manifest.get("addon_version")
    raw_tag = manifest.get("release_tag")
    if not isinstance(raw_version, str):
        raise ValueError(f"Geçersiz addon_version değeri: {raw_version!r}")
    if not isinstance(raw_tag, str):
        raise ValueError(f"Geçersiz release_tag değeri: {raw_tag!r}")
    addon_version = _validate_version(raw_version)
    release_tag = _validate_release_tag(raw_tag)
    zip_sha = _validate_sha256(manifest.get("zip_sha256"), "zip_sha256")
    exe_sha = _validate_sha256(manifest.get("exe_sha256"), "exe_sha256")
    tree_sha = _validate_sha256(manifest.get("tree_sha256"), "tree_sha256")

    text = pin_file.read_text(encoding="utf-8")
    for name, annotation, value in (
        ("EMA_ADDON_VERSION", "str", addon_version),
        ("EMA_RELEASE_TAG", "str", release_tag),
        ("EMA_ZIP_SHA256", "str | None", zip_sha),
        ("EMA_EXE_SHA256", "str | None", exe_sha),
        ("EMA_TREE_SHA256", "str | None", tree_sha),
    ):
        text = _replace_pin_field(text, name, annotation, value, pin_file)
    pin_file.write_text(text, encoding="utf-8")


def apply_pin_file(manifest_path: Path, pin_file: Path) -> None:
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{manifest_path} geçerli bir JSON nesnesi değil.")
    apply_pin_manifest(payload, pin_file)


def write_pin(
    pin_file: Path,
    zip_path: Path,
    exe_path: Path,
    *,
    addon_version: str | None = None,
    release_tag: str | None = None,
) -> dict[str, str]:
    if addon_version is not None:
        manifest = compute_manifest(
            zip_path,
            exe_path,
            addon_version=addon_version,
            release_tag=release_tag,
        )
        apply_pin_manifest(manifest, pin_file)
        return manifest

    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp)
        tree = _tree_digest(Path(tmp))
    digests = {
        "zip_sha256": _validate_sha256(_sha256(zip_path), "zip_sha256"),
        "exe_sha256": _validate_sha256(_sha256(exe_path), "exe_sha256"),
        "tree_sha256": _validate_sha256(tree, "tree_sha256"),
    }
    text = pin_file.read_text(encoding="utf-8")
    for name, value in (
        ("EMA_ZIP_SHA256", digests["zip_sha256"]),
        ("EMA_EXE_SHA256", digests["exe_sha256"]),
        ("EMA_TREE_SHA256", digests["tree_sha256"]),
    ):
        text = _replace_pin_field(text, name, "str | None", value, pin_file)
    pin_file.write_text(text, encoding="utf-8")
    return digests


def write_manifest(manifest_path: Path, manifest: dict[str, str]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--apply-pin", nargs=2, metavar=("MANIFEST_JSON", "PIN_PY"))
    parser.add_argument("--release-tag", default=None)
    parser.add_argument("--pin", default=None)
    parser.add_argument("--write-manifest", default=None)
    parser.add_argument("positional", nargs="*")
    return parser


def main(argv: list[str]) -> int:
    parser = _build_parser()
    try:
        ns = parser.parse_args(argv)
    except SystemExit:
        return 2

    if ns.apply_pin is not None:
        if ns.positional or ns.pin or ns.write_manifest or ns.release_tag is not None:
            print(__doc__, file=sys.stderr)
            return 2
        apply_pin_file(Path(ns.apply_pin[0]), Path(ns.apply_pin[1]))
        return 0

    if len(ns.positional) != 3:
        print(__doc__, file=sys.stderr)
        return 2

    src = Path(ns.positional[0])
    dst_dir = Path(ns.positional[1])
    version = ns.positional[2]
    out = package(src, dst_dir, version)

    if ns.pin is not None or ns.write_manifest is not None:
        manifest = compute_manifest(
            out,
            src / "artemis-ema.exe",
            addon_version=version,
            release_tag=ns.release_tag,
        )
        if ns.write_manifest is not None:
            write_manifest(Path(ns.write_manifest), manifest)
        if ns.pin is not None:
            apply_pin_manifest(manifest, Path(ns.pin))

    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
