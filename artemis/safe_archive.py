"""Güvenli zip açma: zip-slip, mutlak yol, Windows ayrılmış adları, symlink ve boyut sınırı.

EMA eklentisi (ADR 0091) ve fark güncellemesi (ADR 0094) aynı kuralları paylaşır; yalnız
standart kütüphane kullanır ki bağımsız güncelleyici de içe aktarabilsin.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path, PureWindowsPath

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_COPY_CHUNK_BYTES = 64 * 1024
_RESERVED_NAME_RE = re.compile(
    r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?$", re.IGNORECASE
)
_FORBIDDEN_CHARS = frozenset('<>:"|?*') | {chr(c) for c in range(32)}


def validate_zip_member_path(raw_name: str, dest_root: Path) -> Path:
    if not raw_name or "\x00" in raw_name:
        raise ValueError(f"Geçersiz arşiv yolu: {raw_name!r}")
    if (
        raw_name.startswith(("/", "\\"))
        or PureWindowsPath(raw_name).drive
        or _DRIVE_RE.match(raw_name)
    ):
        raise ValueError(f"Arşivde mutlak veya sürücülü yol reddedildi: {raw_name!r}")
    normalized = raw_name.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part and part != "."]
    if not parts:
        raise ValueError(f"Geçersiz arşiv yolu: {raw_name!r}")
    if any(part == ".." for part in parts):
        raise ValueError(f"Arşivde yol kaçışı (..) reddedildi: {raw_name!r}")
    for part in parts:
        if (
            _FORBIDDEN_CHARS.intersection(part)
            or _RESERVED_NAME_RE.match(part.rstrip(" ."))
            or part != part.rstrip(" .")
        ):
            raise ValueError(f"Arşivde Windows'ta geçersiz ad reddedildi: {raw_name!r}")
    target = (dest_root / Path(*parts)).resolve()
    if not target.is_relative_to(dest_root):
        raise ValueError(f"Arşiv hedef klasör dışına çıkıyor: {raw_name!r}")
    return target


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    max_total_bytes: int,
    max_entries: int,
    cancel_message: str = "İşlem iptal edildi.",
    cancelled: Callable[[], bool] | None = None,
) -> None:
    """Zip-slip, sembolik bağlantı ve boyut taşmasına karşı doğrulayarak zip açar."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    total_bytes = 0

    with zipfile.ZipFile(zip_path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > max_entries:
            raise ValueError("Arşiv çok fazla dosya içeriyor.")
        for info in infos:
            if cancelled is not None and cancelled():
                raise ValueError(cancel_message)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"Arşivde sembolik bağlantı reddedildi: {info.filename!r}")
            if info.is_dir():
                if info.filename in ("", ".", "./"):
                    continue
                target_dir = validate_zip_member_path(info.filename, dest_root)
                target_dir.mkdir(parents=True, exist_ok=True)
                continue

            target = validate_zip_member_path(info.filename, dest_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, open(target, "wb") as out:
                while chunk := src.read(_COPY_CHUNK_BYTES):
                    if cancelled is not None and cancelled():
                        raise ValueError(cancel_message)
                    total_bytes += len(chunk)
                    if total_bytes > max_total_bytes:
                        raise ValueError("Açılan arşiv toplam boyut sınırını aştı.")
                    out.write(chunk)
            if sys.platform != "win32" and (mode & 0o111):
                with contextlib.suppress(OSError):
                    os.chmod(target, (mode & 0o777) | 0o644)
