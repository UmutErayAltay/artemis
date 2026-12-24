"""Masaüstü uygulaması için sınırlı çökme ve Qt ileti günlüğü (`crash.log`).

Paketlenmiş pencereli `Artemis.exe`'de konsol olmadığından Qt `qFatal`/abort ve yerel
çökmeler sessizce kayboluyordu. Bu modül `faulthandler` ve `qInstallMessageHandler`
çıktılarını `<state_dir>/crash.log` dosyasına ekler, dosya boyutunu ~256 KB ile sınırlar
ve ortam sırları ile Bearer belirteçlerini diske yazmadan önce temizler.
"""

from __future__ import annotations

import atexit
import contextlib
import faulthandler
import io
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMessageLogContext, QtMsgType, qInstallMessageHandler

from artemis.safety.audit import redact

CRASH_LOG_NAME = "crash.log"
DEFAULT_MAX_BYTES = 256 * 1024
_MAX_MESSAGE_CHARS = 2000

_QT_LEVEL_NAMES: dict[QtMsgType, str] = {
    QtMsgType.QtWarningMsg: "WARNING",
    QtMsgType.QtCriticalMsg: "CRITICAL",
    QtMsgType.QtFatalMsg: "FATAL",
}


def _keep_tail(data: bytes, max_bytes: int) -> bytes:
    """En fazla `max_bytes` baytlık kuyruğu satır ve UTF-8 sınırına hizalayarak döndürür."""
    if max_bytes <= 0:
        return b""
    if len(data) <= max_bytes:
        return data
    tail = data[-max_bytes:]
    newline = tail.find(b"\n")
    if 0 <= newline < len(tail) - 1:
        tail = tail[newline + 1 :]
    else:
        # Satır sınırı yoksa bölünmüş çok baytlı UTF-8 başlangıcını temizle.
        tail = tail.decode("utf-8", errors="ignore").encode("utf-8")
    return tail


def _sanitize_inline(text: str, *, limit: int = _MAX_MESSAGE_CHARS) -> str:
    cleaned = str(redact(text))
    cleaned = cleaned.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[:limit] + "…"
    return cleaned


def format_qt_message(
    msg_type: QtMsgType,
    context: QMessageLogContext | None,
    message: str,
    *,
    now: datetime | None = None,
) -> str | None:
    """Qt uyarı/kritik/ölümcül iletisini tek satır günlük kaydına çevirir; debug/info atlanır."""
    level = _QT_LEVEL_NAMES.get(msg_type)
    if level is None:
        return None
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = _sanitize_inline(message)
    file_name = getattr(context, "file", None) if context is not None else None
    line_num = getattr(context, "line", 0) if context is not None else 0
    if isinstance(file_name, str) and file_name:
        safe_file = _sanitize_inline(file_name, limit=260)
        location = (
            f"{safe_file}:{line_num}"
            if isinstance(line_num, int) and line_num > 0
            else safe_file
        )
        return f"{stamp} [QT {level}] ({location}) {body}"
    return f"{stamp} [QT {level}] {body}"


class CrashLogWriter:
    """`faulthandler` dosya tanıtıcısını koruyarak sınırlı boyutta satır ekleyen yazıcı."""

    def __init__(self, path: Path, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.path = Path(path)
        self.max_bytes = max(1024, int(max_bytes))
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle: io.BufferedRandom | None = self.path.open("a+b")
        self._trim_locked()

    @property
    def handle(self) -> io.BufferedRandom:
        if self._handle is None:
            raise RuntimeError("Çökme günlüğü kapatıldı.")
        return self._handle

    def _trim_locked(self) -> None:
        handle = self._handle
        if handle is None:
            return
        handle.flush()
        size = os.fstat(handle.fileno()).st_size
        if size <= self.max_bytes:
            return
        handle.seek(0)
        data = handle.read()
        tail = _keep_tail(data, self.max_bytes)
        handle.seek(0)
        handle.truncate(0)
        if tail:
            handle.write(tail)
        handle.flush()

    def write_line(self, line: str) -> None:
        """Tek satırı sırları temizlenmiş olarak dosyaya ekler ve üst sınırı korur."""
        encoded = (_sanitize_inline(line, limit=_MAX_MESSAGE_CHARS + 512) + "\n").encode(
            "utf-8", errors="replace"
        )
        with self._lock:
            handle = self._handle
            if handle is None:
                return
            handle.seek(0, os.SEEK_END)
            handle.write(encoded)
            handle.flush()
            if os.fstat(handle.fileno()).st_size > self.max_bytes:
                self._trim_locked()

    def close(self) -> None:
        with self._lock:
            handle, self._handle = self._handle, None
            if handle is not None:
                with contextlib.suppress(OSError):
                    handle.flush()
                with contextlib.suppress(OSError):
                    handle.close()


_install_lock = threading.Lock()
_writer: CrashLogWriter | None = None
_previous_qt_handler: Any = None
_atexit_registered = False


def _qt_message_handler(
    msg_type: QtMsgType, context: QMessageLogContext, message: str
) -> None:
    writer = _writer
    if writer is None:
        return
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        formatted = format_qt_message(msg_type, context, message)
        if formatted is not None:
            writer.write_line(formatted)


def install_crash_diagnostics(
    state_dir: Path, *, max_bytes: int = DEFAULT_MAX_BYTES
) -> Path | None:
    """Süreç başına tek kez `faulthandler` ve Qt yakalayıcısını `crash.log`'a bağlar."""
    global _writer, _previous_qt_handler, _atexit_registered
    with _install_lock:
        if _writer is not None:
            return _writer.path
        target = Path(state_dir) / CRASH_LOG_NAME
        try:
            writer = CrashLogWriter(target, max_bytes=max_bytes)
        except OSError:
            return None
        try:
            # Windows, COM'un kendi yakaladığı hatalarda da (0x80010108) bu kaydı tetikler. Çalışan
            # öbür iş parçacıklarının yığınını kilitsiz okumak uygulamayı çökertiyordu (2026-12-24:
            # dört dökümün dördü `_Py_DumpTraceback` içinde); yalnız hatayı veren yazılır.
            faulthandler.enable(file=writer.handle, all_threads=False)
        except (OSError, RuntimeError, ValueError):
            writer.close()
            return None
        _writer = writer
        _previous_qt_handler = qInstallMessageHandler(_qt_message_handler)
        if not _atexit_registered:
            atexit.register(uninstall_crash_diagnostics)
            _atexit_registered = True
        return writer.path


def uninstall_crash_diagnostics() -> None:
    """Kurulu çökme günlüğü ve Qt yakalayıcısını temizce kaldırır."""
    global _writer, _previous_qt_handler
    with _install_lock:
        if _writer is None:
            return
        writer, _writer = _writer, None
        previous, _previous_qt_handler = _previous_qt_handler, None
        with contextlib.suppress(RuntimeError):
            qInstallMessageHandler(previous)
        with contextlib.suppress(RuntimeError, OSError):
            faulthandler.disable()
        writer.close()
