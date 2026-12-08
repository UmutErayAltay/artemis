"""Uygulamaya gömülü EMA eklenti sürümü ve özetleri (K9-5).

EMA eklentisi ana uygulamadan bağımsız sürümle yayımlanır (`EMA_ADDON_VERSION` / `EMA_RELEASE_TAG`).
Release iş akışı `packaging/ema_addon_pin.json` manifestindeki sabit değerleri
`scripts/package_ema_addon.py --apply-pin` ile bu dosyaya uygular; böylece sürüm ve özet
indirilen release'ten değil, imzalı uygulamanın kendisinden gelir. Kaynaktan çalışmada
SHA-256 değerleri boştur ve kurulum `SHA256SUMS.txt`'ye düşer.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

EMA_ADDON_VERSION: str = "0.2.12"
EMA_RELEASE_TAG: str = "v0.2.12"
EMA_ZIP_SHA256: str | None = None
EMA_EXE_SHA256: str | None = None
EMA_TREE_SHA256: str | None = None

EMA_TAMPERED_MSG = "EMA ses motoru dosyası doğrulanamadı; eklentiyi kaldırıp yeniden kurun."
EMA_OUTDATED_MSG = (
    "EMA ses motoru önceki bir eklenti sürümü için kurulmuş; "
    "Ayarlar > Ses > Modeller ve ölçüm'den Güncelle ile yeniden kurun."
)


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_ema_executable(exe: Path, expected: str | None = None) -> None:
    """Gömülü özet varsa yan süreç exe'sini başlatmadan önce doğrular."""
    pinned = EMA_EXE_SHA256 if expected is None else expected
    if not pinned:
        return
    try:
        actual = sha256_file(exe)
    except OSError as error:
        raise RuntimeError(EMA_TAMPERED_MSG) from error
    if actual != pinned.lower():
        raise RuntimeError(EMA_TAMPERED_MSG)


def tree_digest(root: Path) -> str:
    """Klasördeki her dosyanın (posix göreli yol, sha256) çiftlerinin sıralı özeti (K10-1)."""
    outer = hashlib.sha256()
    entries = sorted(
        (path.relative_to(root).as_posix(), path) for path in root.rglob("*") if path.is_file()
    )
    for rel, path in entries:
        outer.update(f"{rel}\x00{sha256_file(path)}\n".encode())
    return outer.hexdigest()


def verify_ema_tree(root: Path, expected: str | None = None) -> None:
    """Gömülü ağaç özeti varsa eklenti klasörünün tamamını (DLL, .pyd, model) doğrular."""
    pinned = EMA_TREE_SHA256 if expected is None else expected
    if not pinned:
        return
    try:
        actual = tree_digest(root)
    except OSError as error:
        raise RuntimeError(EMA_TAMPERED_MSG) from error
    if actual != pinned.lower():
        raise RuntimeError(EMA_TAMPERED_MSG)


if __name__ == "__main__":
    # Release iş akışı paketli exe'de eklenti sürümünün ve özetin gömüldüğünü bununla doğrular.
    sys.exit(
        0
        if (
            EMA_ADDON_VERSION
            and EMA_RELEASE_TAG
            and EMA_ZIP_SHA256
            and EMA_EXE_SHA256
            and EMA_TREE_SHA256
        )
        else 1
    )
