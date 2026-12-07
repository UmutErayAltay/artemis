"""Uygulamaya gömülü EMA eklenti özetleri (K9-5).

Release iş akışı EMA eklentisini ana uygulamadan ÖNCE kurar, paketler ve bu dosyayı
`scripts/package_ema_addon.py --pin` ile gerçek özetlerle yeniden yazar; böylece özet
indirilen release'ten değil, imzalı uygulamanın kendisinden gelir. Kaynaktan çalışmada
değerler boştur ve kurulum `SHA256SUMS.txt`'ye düşer.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

EMA_ZIP_SHA256: str | None = None
EMA_EXE_SHA256: str | None = None
EMA_TREE_SHA256: str | None = None

EMA_TAMPERED_MSG = "EMA ses motoru dosyası doğrulanamadı; eklentiyi kaldırıp yeniden kurun."
EMA_OUTDATED_MSG = (
    "EMA ses motoru önceki bir Artemis sürümü için kurulmuş; "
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
    # Release iş akışı paketli exe'de özetin gömüldüğünü bununla doğrular.
    sys.exit(0 if EMA_ZIP_SHA256 and EMA_EXE_SHA256 and EMA_TREE_SHA256 else 1)
