"""Panel kapanırken çalışan QThread'i güvenle durdurur (2026-11-18 derin tarama).

Neden: ebeveyni panel olan ve hâlâ çalışan QThread panel yıkılınca "Destroyed while thread is
still running" ile süreci çökertir. Önce kesme istenir ve sınırlı süre beklenir; bitmezse
sinyalleri koparılıp ebeveynden ayrılır ve bitene dek `DETACHED` içinde canlı tutulur.
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import time
import weakref
from collections.abc import Iterator
from typing import Any

from PySide6.QtCore import QCoreApplication, QThread

DETACHED: list[QThread] = []

# Tek iş parçacığı için varsayılan bekleme; kapanışta `shared_budget` bunu toplam süreyle sınırlar.
DEFAULT_WAIT_MS = 6000
CLOSE_BUDGET_MS = 2000
EXIT_DRAIN_MS = 5000
_budget_end: float | None = None
_hooked_app: weakref.ref[QCoreApplication] | None = None


@contextlib.contextmanager
def shared_budget(total_ms: int | None = None) -> Iterator[None]:
    """İçerideki tüm `shutdown_thread` çağrıları tek toplam süreyi paylaşır.

    Neden: kapanışta her iş parçacığı sırayla 6 sn beklerse GUI dakikalarca donabilir; süre
    bitince kalanlar beklemeden ayrılır (`DETACHED`). Yalnız GUI iş parçacığından kullanılır."""
    global _budget_end
    previous = _budget_end
    ms = CLOSE_BUDGET_MS if total_ms is None else total_ms
    candidate = time.monotonic() + ms / 1000
    _budget_end = candidate if previous is None else min(previous, candidate)
    try:
        yield
    finally:
        _budget_end = previous


def is_thread_running(thread: QThread | None) -> bool:
    """İş parçacığı canlı ve çalışıyorsa True; silinmiş C++ sarmalayıcısıysa False döner."""
    if thread is None:
        return False
    try:
        return thread.isRunning()
    except RuntimeError:
        return False


def interrupt_threads(*threads: QThread | None) -> None:
    """Kapanıştan önce hepsine aynı anda kesme ister; böylece birlikte sonlanırlar."""
    for thread in threads:
        if thread is not None:
            with contextlib.suppress(RuntimeError):
                if thread.isRunning():
                    thread.requestInterruption()


def _wait_ms(wait_ms: int | None) -> int:
    ms = DEFAULT_WAIT_MS if wait_ms is None else wait_ms
    if _budget_end is None:
        return ms
    return max(0, min(ms, int((_budget_end - time.monotonic()) * 1000)))


def _drop_detached(ref: weakref.ref[QThread]) -> None:
    thread = ref()
    if thread is not None and thread in DETACHED:
        DETACHED.remove(thread)


def shutdown_thread(
    thread: QThread | None, *connections: tuple[str, Any], wait_ms: int | None = None
) -> bool:
    """Çalışan iş parçacığını durdurur; süre dolarsa panelle yıkılmaması için ayırır.

    Ayrıldıysa True döner."""
    if thread is None:
        return False
    try:
        running = thread.isRunning()
    except RuntimeError:
        return False
    if not running:
        return False
    thread.requestInterruption()
    if thread.wait(_wait_ms(wait_ms)):
        return False
    for signal_name, slot in connections:
        signal = getattr(thread, signal_name, None)
        if signal is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                signal.disconnect(slot)
    thread.setParent(None)
    if thread not in DETACHED:
        DETACHED.append(thread)
    install_exit_hooks()
    thread.finished.connect(functools.partial(_drop_detached, weakref.ref(thread)))
    if thread.isFinished() and thread in DETACHED:
        DETACHED.remove(thread)
    return True


_UNPARENTED: set[QThread] = set()


def start_unparented(thread: QThread) -> None:
    """İş parçacığını ebeveynsiz başlatır; bitene dek modül düzeyinde canlı tutar.

    Neden: panel `close` olmadan silinirse (ör. ebeveyn pencere yıkılır) ebeveyni panel olan
    çalışan QThread "Destroyed while thread is still running" ile süreci çökertir (Karne 7:
    Ayarlar açılışında arka plan model taraması). Ebeveynsiz iş parçacığı panelle yıkılmaz;
    bitince kendini siler. Alıcı panel silinmişse Qt bağlantıyı kendisi koparır.
    """
    thread.setParent(None)
    _UNPARENTED.add(thread)
    install_exit_hooks()
    thread.finished.connect(functools.partial(_release_unparented, weakref.ref(thread)))
    thread.start()


def _release_unparented(ref: weakref.ref[QThread]) -> None:
    thread = ref()
    if thread is not None:
        _UNPARENTED.discard(thread)
        with contextlib.suppress(RuntimeError):
            thread.deleteLater()


def drain_threads(timeout_ms: int = EXIT_DRAIN_MS) -> None:
    """Ayrılmış ve ebeveynsiz çalışan tüm QThread'lerden kesme isteyip sınırlı süre bekler.

    Neden: PySide6/Shiboken süreç kapanışında QApplication'ı ve Qt sarmalayıcılarını
    yıkarken hâlâ çalışan bir QThread varsa `~QThread()` içinde Qt
    `qFatal("Destroyed while thread is still running")` ile 0xc0000409 çökmesi üretir.
    """
    active: list[QThread] = []
    seen: set[int] = set()
    for thread in (*list(_UNPARENTED), *list(DETACHED)):
        if id(thread) in seen:
            continue
        seen.add(id(thread))
        with contextlib.suppress(RuntimeError):
            if thread.isRunning():
                thread.requestInterruption()
                active.append(thread)
    if not active:
        return
    deadline = time.monotonic() + max(0, timeout_ms) / 1000
    for thread in active:
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        with contextlib.suppress(RuntimeError):
            if thread.isRunning():
                thread.wait(remaining)
            if not thread.isRunning():
                _UNPARENTED.discard(thread)
                if thread in DETACHED:
                    DETACHED.remove(thread)


def _drain_on_exit() -> None:
    drain_threads(EXIT_DRAIN_MS)


def install_exit_hooks(app: QCoreApplication | None = None) -> None:
    """`aboutToQuit` ve LIFO `atexit` kancasını PySide6 kapanışından önce çalışacak biçimde kurar.

    Neden: `QApplication()` kendi kapanış kancasını kurulum anında `atexit`'e ekler. Bu modül
    `QApplication()`'dan önce içe aktarıldıysa eski `atexit` kaydı PySide6'dan SONRA çalışır ve
    çalışan QThread varken `qFatal` oluşur. `unregister` + `register` ile kancamızı daima LIFO
    yığınının en üstüne taşırız; normal `app.exec()` çıkışında `aboutToQuit` ile de boşaltırız.
    """
    global _hooked_app
    target = app if app is not None else QCoreApplication.instance()
    if target is not None:
        current = _hooked_app() if _hooked_app is not None else None
        if current is not target:
            with contextlib.suppress(RuntimeError, TypeError):
                target.aboutToQuit.connect(_drain_on_exit)
                _hooked_app = weakref.ref(target)
    atexit.unregister(_drain_on_exit)
    atexit.register(_drain_on_exit)


atexit.register(_drain_on_exit)
