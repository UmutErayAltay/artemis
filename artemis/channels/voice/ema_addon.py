"""İsteğe bağlı EMA ses motoru yan süreç eklentisini indirme, doğrulama ve kurma (ADR 0091)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path, PureWindowsPath

import httpx

from artemis.channels.voice import ema_pin
from artemis.config.paths import (
    ema_addon_dir,
    ema_addon_size_file,
    ema_addon_version_file,
    ema_sidecar_executable,
)

EMA_ADDON_REPO = "UmutErayAltay/artemis"
EMA_RELEASE_BASE_URL = f"https://github.com/{EMA_ADDON_REPO}/releases/download"
EMA_MAX_DOWNLOAD_BYTES = 600 * 1024 * 1024
EMA_MANIFEST_MAX_BYTES = 1024 * 1024
# Kurulum öncesi yaklaşık boyut sabitleri: sıkıştırılmış sürüm arşivi ~280 MB,
# açıldıktan sonra CPU PyTorch (~573 MB) + EMA ağırlıkları (~99 MB) diskte ~680 MB yer tutar.
EMA_APPROX_DOWNLOAD_MB = 280
EMA_APPROX_DISK_MB = 680
EMA_APPROX_SIZE_MB = EMA_APPROX_DOWNLOAD_MB
EMA_MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
EMA_MAX_ZIP_ENTRIES = 50_000
EMA_INSTALL_LOCK_NAME = ".ema.install.lock"
EMA_INSTALL_BUSY_MSG = "EMA eklenti kurulumu zaten sürüyor."

_ACTIVE_INSTALLS_LOCK = threading.Lock()
_ACTIVE_INSTALL_DIRS: set[Path] = set()

_VERSION_RE = re.compile(r"^\d+(?:\.\d+)+(?:[a-zA-Z0-9._-]+)?$")
_RELEASE_TAG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_COPY_CHUNK_BYTES = 64 * 1024
# Windows ayrılmış aygıt adları (uzantılı biçimleri de: "NUL.txt") ve ADS/yasak karakterler (#59).
_RESERVED_NAME_RE = re.compile(
    r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?$", re.IGNORECASE
)
_FORBIDDEN_CHARS = frozenset('<>:"|?*') | {chr(c) for c in range(32)}

UrlFetchFn = Callable[[str], bytes]
StreamFetchFn = Callable[[str], Iterable[bytes]]
ProgressFn = Callable[[int, int | None], None]
PhaseFn = Callable[[str], None]
CancelFn = Callable[[], bool]


def target_addon_version() -> str:
    """Bu Artemis derlemesinin hedeflediği EMA eklenti sürümünü döndürür."""
    return ema_pin.EMA_ADDON_VERSION


def target_release_tag() -> str:
    """Bu Artemis derlemesinin hedeflediği EMA GitHub Release etiketini döndürür."""
    return ema_pin.EMA_RELEASE_TAG


def _normalize_version(version: str | None = None) -> str:
    raw = target_addon_version() if version is None else version
    cleaned = raw.strip().lstrip("vV")
    if not cleaned or cleaned == "0.0.0" or _VERSION_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Geçersiz EMA eklenti sürümü: {raw!r}")
    return cleaned


def _normalize_release_tag(tag: str) -> str:
    cleaned = tag.strip()
    if (
        not cleaned
        or _RELEASE_TAG_RE.fullmatch(cleaned) is None
        or ".." in cleaned
        or cleaned == "."
    ):
        raise ValueError(f"Geçersiz EMA sürüm etiketi: {tag!r}")
    return cleaned


def installed_version(addon_dir: Path | None = None) -> str | None:
    """Kurulu EMA eklentisinin sürüm işaretçisini okur; yoksa veya geçersizse `None` döner."""
    marker = ema_addon_version_file(addon_dir)
    try:
        with marker.open("rb") as handle:
            raw_bytes = handle.read(128)
        raw = raw_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    cleaned = raw.strip().lstrip("vV")
    if not cleaned or cleaned == "0.0.0" or _VERSION_RE.fullmatch(cleaned) is None:
        return None
    return cleaned


def addon_matches_target_version(addon_dir: Path | None = None) -> bool:
    """Sürüm işaretçisi mevcutsa ve hedef EMA eklenti sürümüyle eşleşiyorsa True döner."""
    installed = installed_version(addon_dir)
    if installed is None:
        return False
    target = target_addon_version().strip().lstrip("vV")
    return bool(target) and target != "0.0.0" and installed == target


def _write_version_marker(addon_dir: Path, version: str) -> None:
    """Kurulum sonrası sürüm işaretçisini eklenti klasörü dışına atomik olarak yazar."""
    marker = ema_addon_version_file(addon_dir)
    marker.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=marker.parent, prefix=f".{marker.name}.", suffix=".tmp"
    )
    os.close(fd)
    temp = Path(temp_name)
    try:
        temp.write_text(f"{version}\n", encoding="utf-8")
        os.replace(temp, marker)
    finally:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)


def compute_dir_size_bytes(
    path: Path,
    *,
    cancelled: CancelFn | None = None,
) -> int:
    """Klasörün bayt boyutunu `os.scandir` ile hızlı ve kesilebilir biçimde hesaplar.

    Neden: Windows'ta `Path.rglob` + `stat()` her dosya için ek sistem çağrısı yapar;
    `os.scandir` `WIN32_FIND_DATA` içinden boyutu ek çağrısız okur ve kesme isteğinde hızla durur.
    """
    try:
        if path.is_file():
            return path.stat().st_size
        if not path.is_dir():
            return 0
    except OSError:
        return 0
    total = 0
    stack: list[Path] = [path]
    seen = 0
    while stack:
        if cancelled is not None and cancelled():
            return 0
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    seen += 1
                    if seen % 64 == 0 and cancelled is not None and cancelled():
                        return 0
                    with contextlib.suppress(OSError):
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def _ema_size_fingerprint(addon_dir: Path) -> tuple[int, int, int, str | None] | None:
    """EMA kurulumunun hızlı parmak izi: `(dir_mtime_ns, exe_size, exe_mtime_ns, version)`."""
    exe = ema_sidecar_executable(addon_dir)
    try:
        dir_st = addon_dir.stat()
        exe_st = exe.stat()
    except OSError:
        return None
    if exe_st.st_size <= 0:
        return None
    return (dir_st.st_mtime_ns, exe_st.st_size, exe_st.st_mtime_ns, installed_version(addon_dir))


def read_cached_ema_size(addon_dir: Path | None = None) -> int | None:
    """Önbellekteki EMA disk boyutunu döndürür; işaretçi/dosya değiştiyse `None` döner."""
    target_dir = ema_addon_dir() if addon_dir is None else Path(addon_dir)
    fingerprint = _ema_size_fingerprint(target_dir)
    if fingerprint is None:
        return None
    cache_file = ema_addon_size_file(target_dir)
    try:
        with cache_file.open("rb") as handle:
            raw = handle.read(512)
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    size_bytes = payload.get("size_bytes")
    if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes <= 0:
        return None
    dir_mtime_ns, exe_size, exe_mtime_ns, version = fingerprint
    if (
        payload.get("dir_mtime_ns") == dir_mtime_ns
        and payload.get("exe_size") == exe_size
        and payload.get("exe_mtime_ns") == exe_mtime_ns
        and payload.get("version") == version
    ):
        return size_bytes
    return None


def write_cached_ema_size(addon_dir: Path, size_bytes: int) -> None:
    """EMA disk boyutu önbelleğini eklenti klasörü dışına atomik olarak yazar."""
    if size_bytes <= 0:
        return
    fingerprint = _ema_size_fingerprint(addon_dir)
    if fingerprint is None:
        return
    dir_mtime_ns, exe_size, exe_mtime_ns, version = fingerprint
    cache_file = ema_addon_size_file(addon_dir)
    payload = {
        "size_bytes": int(size_bytes),
        "dir_mtime_ns": dir_mtime_ns,
        "exe_size": exe_size,
        "exe_mtime_ns": exe_mtime_ns,
        "version": version,
    }
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            dir=cache_file.parent, prefix=f".{cache_file.name}.", suffix=".tmp"
        )
        os.close(fd)
        temp = Path(temp_name)
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(temp, cache_file)
        finally:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
    except OSError:
        return


def ema_release_urls(
    version: str | None = None,
    *,
    release_tag: str | None = None,
) -> tuple[str, str, str]:
    """Hedef eklenti sürümüne kilitli EMA zip ve SHA256SUMS.txt adreslerini döndürür."""
    cleaned = _normalize_version(version)
    if release_tag is not None:
        tag = _normalize_release_tag(release_tag)
    elif version is None:
        tag = _normalize_release_tag(target_release_tag())
    else:
        target_ver = _normalize_version(target_addon_version())
        tag = (
            _normalize_release_tag(target_release_tag())
            if cleaned == target_ver
            else f"v{cleaned}"
        )
    asset_name = f"Artemis-EMA-{cleaned}.zip"
    release_prefix = f"{EMA_RELEASE_BASE_URL}/{tag}"
    return (
        asset_name,
        f"{release_prefix}/{asset_name}",
        f"{release_prefix}/SHA256SUMS.txt",
    )


def parse_sha256sums(text: str, filename: str) -> str:
    """`SHA256SUMS.txt` içeriğinden hedef dosya adına karşılık gelen SHA-256 özetini çıkarır."""
    target = filename.strip()
    if not target:
        raise ValueError("Hedef dosya adı boş olamaz.")
    seen: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _SHA256_LINE_RE.match(stripped)
        if match is None:
            continue
        digest = match.group(1).lower()
        name = match.group(2).strip()
        if name in seen and seen[name] != digest:
            raise ValueError(f"SHA256SUMS.txt içinde çakışan özet: {name}")
        seen[name] = digest
    if target not in seen:
        raise ValueError(f"SHA256SUMS.txt içinde dosya özeti bulunamadı: {target}")
    return seen[target]


# Yönlendirmeler dahil yalnız bu alan adları (ve alt alanları) indirilir (K9-6).
_ALLOWED_DOWNLOAD_HOSTS = ("github.com", "githubusercontent.com")


def _require_https_request(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise ValueError("Yalnız HTTPS adresleri indirilebilir (yönlendirme reddedildi).")
    host = (request.url.host or "").lower().rstrip(".")
    if not any(host == h or host.endswith("." + h) for h in _ALLOWED_DOWNLOAD_HOSTS):
        raise ValueError(f"İndirme bu sunucuya yönlendirilemez: {host}")


def _validate_release_url(url: str) -> None:
    if not url.startswith(f"{EMA_RELEASE_BASE_URL}/"):
        raise ValueError("EMA eklentisi yalnız resmi GitHub Releases adresinden indirilebilir.")


def _default_url_fetch(url: str) -> bytes:
    _validate_release_url(url)
    try:
        with (
            httpx.Client(
                follow_redirects=True,
                timeout=60.0,
                event_hooks={"request": [_require_https_request]},
            ) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > EMA_MANIFEST_MAX_BYTES:
                    raise OSError("SHA256SUMS.txt boyut sınırını aştı.")
            return bytes(body)
    except httpx.HTTPError as exc:
        raise OSError(
            f"EMA eklenti manifesti indirilemedi (ağ hatası): {type(exc).__name__}"
        ) from exc


def _parse_content_length(value: str | None) -> int | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped.isdecimal():
        return None
    parsed = int(stripped)
    return parsed if parsed > 0 else None


def _stream_https_to_file(
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    progress: ProgressFn | None,
    cancelled: CancelFn | None,
) -> tuple[int, str]:
    _validate_release_url(url)
    hasher = hashlib.sha256()
    downloaded = 0
    try:
        with (
            httpx.Client(
                follow_redirects=True,
                timeout=120.0,
                event_hooks={"request": [_require_https_request]},
            ) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            total = _parse_content_length(response.headers.get("content-length"))
            if total is not None and total > max_bytes:
                raise OSError("EMA eklentisi indirilemedi: dosya boyut sınırını aştı.")
            with open(dest, "wb") as handle:
                for chunk in response.iter_bytes():
                    if cancelled is not None and cancelled():
                        raise ValueError("EMA eklenti indirmesi iptal edildi.")
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise OSError("EMA eklentisi indirilemedi: dosya boyut sınırını aştı.")
                    handle.write(chunk)
                    hasher.update(chunk)
                    if progress is not None:
                        progress(downloaded, total)
    except httpx.HTTPError as exc:
        raise OSError(
            f"EMA eklentisi indirilemedi (ağ hatası): {type(exc).__name__}"
        ) from exc
    return downloaded, hasher.hexdigest().lower()


def _download_zip_to_temp(
    zip_url: str,
    dest: Path,
    *,
    max_bytes: int,
    url_fetcher: UrlFetchFn | None,
    stream_fetcher: StreamFetchFn | None,
    progress: ProgressFn | None,
    cancelled: CancelFn | None,
) -> tuple[int, str]:
    if stream_fetcher is not None:
        hasher = hashlib.sha256()
        downloaded = 0
        with open(dest, "wb") as handle:
            for chunk in stream_fetcher(zip_url):
                if cancelled is not None and cancelled():
                    raise ValueError("EMA eklenti indirmesi iptal edildi.")
                if not chunk:
                    continue
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    raise OSError("EMA eklentisi indirilemedi: dosya boyut sınırını aştı.")
                handle.write(chunk)
                hasher.update(chunk)
                if progress is not None:
                    progress(downloaded, None)
        return downloaded, hasher.hexdigest().lower()

    if url_fetcher is not None:
        if cancelled is not None and cancelled():
            raise ValueError("EMA eklenti indirmesi iptal edildi.")
        data = url_fetcher(zip_url)
        if cancelled is not None and cancelled():
            raise ValueError("EMA eklenti indirmesi iptal edildi.")
        if len(data) > max_bytes:
            raise OSError("EMA eklentisi indirilemedi: dosya boyut sınırını aştı.")
        dest.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest().lower()
        if progress is not None:
            progress(len(data), len(data))
        return len(data), digest

    return _stream_https_to_file(
        zip_url,
        dest,
        max_bytes=max_bytes,
        progress=progress,
        cancelled=cancelled,
    )


def _validate_zip_member_path(raw_name: str, dest_root: Path) -> Path:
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


def _is_stale_ema_temp_name(name: str, target_name: str = "ema") -> bool:
    """Yalnız Artemis'in kendi EMA geçici dosya/klasör öneklerini tanır."""
    if name.startswith(".ema-") and name.endswith(".zip.tmp"):
        return True
    prefixes = [
        ".ema-extract-",
        ".ema-stage-",
        ".ema.bak-",
        ".ema.del-",
    ]
    if target_name and target_name != "ema":
        prefixes.append(f".{target_name}.bak-")
        prefixes.append(f".{target_name}.del-")
    return any(name.startswith(prefix) for prefix in prefixes)


def cleanup_stale_ema_temps(
    engines_dir: Path, *, target_name: str = "ema"
) -> list[Path]:
    """Önceki yarıda kalan EMA kurulumlarından kalan geçici dosya/klasörleri siler.

    Yalnız özel kurulum kilidi alındıktan sonra çağrılır; kendi öneklerimizle eşleşmeyen
    hiçbir dosya veya klasöre asla dokunmaz.
    """
    removed: list[Path] = []
    if not engines_dir.is_dir():
        return removed
    try:
        entries = list(engines_dir.iterdir())
    except OSError:
        return removed
    for entry in entries:
        if not _is_stale_ema_temp_name(entry.name, target_name):
            continue
        try:
            if entry.is_symlink() or entry.is_file():
                entry.unlink(missing_ok=True)
                removed.append(entry)
            elif entry.is_dir():
                shutil.rmtree(entry, ignore_errors=False)
                removed.append(entry)
        except OSError:
            continue
    return removed


_LOCK_BUSY_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EACCES", None),
        getattr(errno, "EAGAIN", None),
        getattr(errno, "EWOULDBLOCK", None),
        getattr(errno, "EDEADLK", None),
    )
    if code is not None
)


@contextlib.contextmanager
def _ema_install_lock(target_dir: Path) -> Iterator[None]:
    """Aynı anda yalnızca tek EMA kurulumunun çalışmasını süreç içi ve dosya kilidiyle sağlar."""
    resolved = target_dir.resolve()
    with _ACTIVE_INSTALLS_LOCK:
        if resolved in _ACTIVE_INSTALL_DIRS:
            raise RuntimeError(EMA_INSTALL_BUSY_MSG)
        _ACTIVE_INSTALL_DIRS.add(resolved)
    engines_dir = resolved.parent
    lock_path = engines_dir / EMA_INSTALL_LOCK_NAME
    fd: int | None = None
    locked = False
    try:
        engines_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        if sys.platform == "win32":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"1")
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno in _LOCK_BUSY_ERRNOS:
                    raise RuntimeError(EMA_INSTALL_BUSY_MSG) from exc
                raise
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in _LOCK_BUSY_ERRNOS:
                    raise RuntimeError(EMA_INSTALL_BUSY_MSG) from exc
                raise
        locked = True
        yield
    finally:
        if fd is not None:
            if locked:
                with contextlib.suppress(OSError):
                    if sys.platform == "win32":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.close(fd)
        # POSIX fcntl.flock kilit-dosyası-silme yarışını önlemek için kilit dosyası silinmez.
        with _ACTIVE_INSTALLS_LOCK:
            _ACTIVE_INSTALL_DIRS.discard(resolved)


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    max_total_bytes: int = EMA_MAX_EXTRACTED_BYTES,
    max_entries: int = EMA_MAX_ZIP_ENTRIES,
    cancelled: CancelFn | None = None,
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
                raise ValueError("EMA eklenti kurulumu iptal edildi.")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"Arşivde sembolik bağlantı reddedildi: {info.filename!r}")
            if info.is_dir():
                if info.filename in ("", ".", "./"):
                    continue
                target_dir = _validate_zip_member_path(info.filename, dest_root)
                target_dir.mkdir(parents=True, exist_ok=True)
                continue

            target = _validate_zip_member_path(info.filename, dest_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, open(target, "wb") as out:
                while chunk := src.read(_COPY_CHUNK_BYTES):
                    if cancelled is not None and cancelled():
                        raise ValueError("EMA eklenti kurulumu iptal edildi.")
                    total_bytes += len(chunk)
                    if total_bytes > max_total_bytes:
                        raise ValueError("Açılan arşiv toplam boyut sınırını aştı.")
                    out.write(chunk)
            if sys.platform != "win32" and (mode & 0o111):
                with contextlib.suppress(OSError):
                    os.chmod(target, (mode & 0o777) | 0o644)


def _locate_extracted_root(extract_dir: Path, exe_name: str) -> Path:
    direct_exe = extract_dir / exe_name
    if direct_exe.is_file() and direct_exe.stat().st_size > 0:
        return extract_dir
    children = list(extract_dir.iterdir())
    if len(children) == 1 and children[0].is_dir():
        nested_exe = children[0] / exe_name
        if nested_exe.is_file() and nested_exe.stat().st_size > 0:
            return children[0]
    raise ValueError(f"EMA eklenti arşivi beklenen yürütülebilir dosyayı içermiyor ({exe_name}).")


def _swap_directory_atomic(staging_dir: Path, target_dir: Path) -> None:
    if not target_dir.exists():
        os.replace(staging_dir, target_dir)
        return
    backup_dir = Path(
        tempfile.mkdtemp(dir=target_dir.parent, prefix=f".{target_dir.name}.bak-")
    )
    backup_dir.rmdir()
    os.replace(target_dir, backup_dir)
    try:
        os.replace(staging_dir, target_dir)
    except OSError:
        with contextlib.suppress(OSError):
            os.replace(backup_dir, target_dir)
        raise
    shutil.rmtree(backup_dir, ignore_errors=True)


def _pinned_zip_sha(asset_name: str) -> str | None:
    """Gömülü özet yalnız hedeflenen EMA eklentisi sürümü için geçerlidir (K9-5)."""
    if not ema_pin.EMA_ZIP_SHA256 or asset_name != ema_release_urls()[0]:
        return None
    return ema_pin.EMA_ZIP_SHA256.lower()


def install_ema_addon(
    addon_dir: Path | None = None,
    *,
    version: str | None = None,
    release_tag: str | None = None,
    url_fetcher: UrlFetchFn | None = None,
    stream_fetcher: StreamFetchFn | None = None,
    progress: ProgressFn | None = None,
    phase: PhaseFn | None = None,
    cancelled: CancelFn | None = None,
    windows: bool | None = None,
) -> Path:
    """EMA eklentisini indirir, SHA-256 doğrular, güvenle açar ve atomik olarak kurar."""
    target_dir = ema_addon_dir() if addon_dir is None else Path(addon_dir)
    resolved_target = target_dir.resolve()
    if resolved_target == resolved_target.parent:
        raise ValueError("Kök klasöre eklenti kurulamaz.")

    cleaned_version = _normalize_version(version)
    asset_name, zip_url, manifest_url = ema_release_urls(
        cleaned_version if version is not None else None,
        release_tag=release_tag,
    )

    with _ema_install_lock(resolved_target):
        cleanup_stale_ema_temps(resolved_target.parent, target_name=resolved_target.name)

        expected_sha = _pinned_zip_sha(asset_name)
        if expected_sha is None:
            # Kaynaktan çalışma: gömülü özet yok, release manifestine güvenilir.
            manifest_fetcher = url_fetcher or _default_url_fetch
            manifest_bytes = manifest_fetcher(manifest_url)
            try:
                manifest_text = manifest_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("SHA256SUMS.txt UTF-8 olarak okunamadı.") from exc
            expected_sha = parse_sha256sums(manifest_text, asset_name)

        target_dir.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_zip_name = tempfile.mkstemp(
            dir=target_dir.parent, prefix=".ema-", suffix=".zip.tmp"
        )
        os.close(fd)
        temp_zip = Path(temp_zip_name)
        extract_dir: Path | None = None
        staging_dir: Path | None = None

        try:
            if phase is not None:
                phase("downloading")
            downloaded, actual_sha = _download_zip_to_temp(
                zip_url,
                temp_zip,
                max_bytes=EMA_MAX_DOWNLOAD_BYTES,
                url_fetcher=url_fetcher,
                stream_fetcher=stream_fetcher,
                progress=progress,
                cancelled=cancelled,
            )
            if downloaded <= 0:
                raise ValueError(f"İndirilen EMA arşivi boş: {asset_name}")
            if actual_sha.lower() != expected_sha.lower():
                raise ValueError(
                    f"SHA-256 doğrulaması başarısız ({asset_name}): {actual_sha[:12]}…"
                )
            if cancelled is not None and cancelled():
                raise ValueError("EMA eklenti kurulumu iptal edildi.")

            if phase is not None:
                phase("extracting")
            extract_dir = Path(tempfile.mkdtemp(dir=target_dir.parent, prefix=".ema-extract-"))
            try:
                safe_extract_zip(temp_zip, extract_dir, cancelled=cancelled)
            except zipfile.BadZipFile as exc:
                raise ValueError("İndirilen EMA arşivi geçerli bir zip dosyası değil.") from exc

            exe_name = ema_sidecar_executable(Path("."), windows=windows).name
            source_root = _locate_extracted_root(extract_dir, exe_name)
            if source_root == extract_dir:
                staging_dir = extract_dir
                extract_dir = None
            else:
                staging_dir = Path(
                    tempfile.mkdtemp(dir=target_dir.parent, prefix=".ema-stage-")
                )
                staging_dir.rmdir()
                os.replace(source_root, staging_dir)

            if cancelled is not None and cancelled():
                raise ValueError("EMA eklenti kurulumu iptal edildi.")

            if phase is not None:
                phase("verifying")
            exe_path = ema_sidecar_executable(staging_dir, windows=windows)
            try:
                ema_pin.verify_ema_executable(exe_path)
                ema_pin.verify_ema_tree(staging_dir)
            except RuntimeError as exc:
                raise ValueError(str(exc)) from exc

            if cancelled is not None and cancelled():
                raise ValueError("EMA eklenti kurulumu iptal edildi.")

            if phase is not None:
                phase("installing")
            _swap_directory_atomic(staging_dir, target_dir)
            staging_dir = None
            _write_version_marker(target_dir, cleaned_version)
            installed_size = compute_dir_size_bytes(target_dir)
            if installed_size > 0:
                write_cached_ema_size(target_dir, installed_size)
            return ema_sidecar_executable(target_dir, windows=windows)
        finally:
            with contextlib.suppress(OSError):
                temp_zip.unlink(missing_ok=True)
            if extract_dir is not None:
                shutil.rmtree(extract_dir, ignore_errors=True)
            if staging_dir is not None:
                shutil.rmtree(staging_dir, ignore_errors=True)


def remove_ema_addon(addon_dir: Path | None = None) -> bool:
    """Kurulu EMA yan süreç eklenti klasörünü kaldırır."""
    target_dir = ema_addon_dir() if addon_dir is None else Path(addon_dir)
    resolved = target_dir.resolve()
    if resolved == resolved.parent:
        raise ValueError("Kök klasör silinemez.")
    marker = ema_addon_version_file(target_dir)
    size_cache = ema_addon_size_file(target_dir)
    if not target_dir.exists():
        with contextlib.suppress(OSError):
            marker.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            size_cache.unlink(missing_ok=True)
        return False
    # Önce tek adımda kenara al: yan süreç exe'yi kilitliyse Windows yeniden adlandırmayı
    # reddeder ve hiçbir dosya silinmez (yarım kaldırma yok, K9-3).
    trash_dir = Path(tempfile.mkdtemp(dir=target_dir.parent, prefix=f".{target_dir.name}.del-"))
    trash_dir.rmdir()
    try:
        os.replace(target_dir, trash_dir)
    except PermissionError as error:
        raise RuntimeError(
            "EMA ses motoru şu an kullanımda; sesi kapatıp yeniden deneyin."
        ) from error
    shutil.rmtree(trash_dir, ignore_errors=True)
    with contextlib.suppress(OSError):
        marker.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        size_cache.unlink(missing_ok=True)
    return True
