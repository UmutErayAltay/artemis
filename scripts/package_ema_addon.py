"""EMA yan süreç klasörünü sürüm adlı zip'e paketler (release iş akışı).

Kullanım: python scripts/package_ema_addon.py <kaynak_klasör> <hedef_klasör> <sürüm>
"""

from __future__ import annotations

import sys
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


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = package(Path(argv[0]), Path(argv[1]), argv[2])
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
