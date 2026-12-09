"""Sürüm için fark güncellemesi varlıklarını üretir (ADR 0094 Faz 1).

Kullanım: python scripts/make_update_assets.py <dist/Artemis> <çıktı> <sürüm> [eski manifestler...]

`Artemis-Manifest-<sürüm>.json` her zaman yazılır. Verilen her eski manifest için (yalnız yeni
sürümden eskiyse) `Artemis-Delta-<eski>-to-<yeni>.zip` üretilir; eski sürüm sayısını (K=3) iş akışı
seçer. Eski manifestler önceki release'lerden indirilir; manifesti olmayan sürümler tam kurucuyla
güncellenir.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from artemis import update_delta  # noqa: E402


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    dist_dir, out_dir, version = Path(args[0]), Path(args[1]), args[2]
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = update_delta.build_manifest(dist_dir, version)
    manifest_path = out_dir / f"Artemis-Manifest-{version}.json"
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    # Kendi yazdığımız manifest de doğrulayıcıdan geçmeli; istemci aynı kuralla okur.
    update_delta.load_manifest(manifest_path)
    print(f"{manifest_path.name}: {len(manifest['files'])} dosya")  # type: ignore[arg-type]
    for old_path in (Path(item) for item in args[3:]):
        old = update_delta.load_manifest(old_path)
        old_version = str(old["version"])
        if _version_tuple(old_version) >= _version_tuple(version):
            print(f"atlandı (yeni değil): {old_path.name}")
            continue
        delta_path = out_dir / f"Artemis-Delta-{old_version}-to-{version}.zip"
        info = update_delta.build_delta(dist_dir, manifest, old, delta_path)
        changed = info["changed"]
        removed = info["removed"]
        assert isinstance(changed, dict) and isinstance(removed, list)
        print(
            f"{delta_path.name}: {len(changed)} değişen, {len(removed)} silinen, "
            f"{delta_path.stat().st_size / 1e6:.1f} MB"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
