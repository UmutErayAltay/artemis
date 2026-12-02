"""EMA yan süreç klasörünü sürüm adlı zip'e paketler (release iş akışı).

Kullanım: python scripts/package_ema_addon.py <kaynak> <hedef> <sürüm> [--pin <ema_pin.py>]

`--pin` verilirse zip ve exe özetleri ana uygulamaya gömülmek üzere `ema_pin.py`'ye yazılır
(K9-5); bu yüzden iş akışı bu adımı ana PyInstaller paketinden önce koşturur.
"""

from __future__ import annotations

import hashlib
import re
import sys
import tempfile
import zipfile
from pathlib import Path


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


def write_pin(pin_file: Path, zip_path: Path, exe_path: Path) -> None:
    text = pin_file.read_text(encoding="utf-8")
    # Ağaç özeti kaynak klasörden değil, kullanıcının açacağı zip'ten hesaplanır.
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp)
        tree = _tree_digest(Path(tmp))
    for name, value in (
        ("EMA_ZIP_SHA256", _sha256(zip_path)),
        ("EMA_EXE_SHA256", _sha256(exe_path)),
        ("EMA_TREE_SHA256", tree),
    ):
        text, count = re.subn(
            rf"^{name}: str \| None = .*$",
            f'{name}: str | None = "{value}"',
            text,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError(f"{pin_file} içinde {name} satırı bulunamadı.")
    pin_file.write_text(text, encoding="utf-8")


def main(argv: list[str]) -> int:
    pin: Path | None = None
    if len(argv) == 5 and argv[3] == "--pin":
        pin = Path(argv[4])
    elif len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(argv[0])
    out = package(src, Path(argv[1]), argv[2])
    if pin is not None:
        write_pin(pin, out, src / "artemis-ema.exe")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
