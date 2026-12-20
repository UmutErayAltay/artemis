"""Bilgisayar kullanımı oturumunun masaüstü tarafı (ADR 0039): Esc, durum satırı, onay.

Qt'siz tutulur; bridge işçi iş parçacığı bunu `services["computer_host"]` olarak kaydeder,
`computer_use` aracı yalnız burada bulunan Esc kısayoluna ve onay köprüsüne güvenir. Başka
kanalda (CLI) host yoktur ve araç çalışmayı reddeder. Gömülü Telegram kanalı kendi
host'unu kurar (ADR 0053); ekran kilidi (`SCREEN_LOCK`) iki host arasında ortaktır.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import Any

from artemis.channels.desktop.hotkey import GlobalHotkey
from artemis.computer.session import SCREEN_LOCK, ScreenBusyError
from artemis.i18n import t

# (durdurma olayı, adım bildirimi, onay) — oturum boyunca araca verilen üçlü.
SessionHandles = tuple[
    threading.Event, Callable[[str], None], Callable[[str, dict[str, Any]], bool]
]

_ESC_UNAVAILABLE = "Esc kısayolu kullanılamıyor; durdurmak için İptal düğmesini kullanın"
_ESC_AGAIN = "Durdurmak için Esc'e bir kez daha basın"
# Esc'e art arda iki basış arası en çok bu kadar: tek (örn. modelin kendi) Esc'i oturumu bitirmesin.
ESC_DOUBLE_WINDOW = 1.5


class ComputerHost:
    def __init__(
        self,
        approve: Callable[[str, dict[str, Any]], bool],
        emit_status: Callable[[str], None],
        on_escape: Callable[[], object] | None = None,
        *,
        on_session_start: Callable[[], object] | None = None,
        on_session_end: Callable[[], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._approve = approve
        self._emit_status = emit_status
        self._on_escape = on_escape
        self._on_session_start = on_session_start
        self._on_session_end = on_session_end
        self._stop: threading.Event | None = None
        self._clock = clock
        self._last_escape: float | None = None

    @property
    def active(self) -> bool:
        return self._stop is not None

    def stop_active(self) -> bool:
        """Esc kısayolunun yaptığı: oturum bayrağını kaldırır ve turu iptal ettirir.

        Bayrak adım arasında bakılır; süren model çağrısını ve beklemeyi kesmek için tur da
        İptal düğmesiyle aynı yoldan iptal edilir. Oturum yoksa False döner.
        """
        stop = self._stop
        if stop is None:
            return False
        stop.set()
        if self._on_escape is not None:
            self._on_escape()
        return True

    def _escape(self) -> None:
        """Esc kısayolu: ilk basış uyarır, ESC_DOUBLE_WINDOW içindeki ikincisi durdurur."""
        if self._stop is None:
            return
        now = self._clock()
        last, self._last_escape = self._last_escape, now
        if last is not None and now - last <= ESC_DOUBLE_WINDOW:
            self._last_escape = None
            self.stop_active()
            return
        self._emit_status(t(_ESC_AGAIN))

    @contextmanager
    def session(self) -> Iterator[SessionHandles]:
        # Ekran süreç genelinde tek oturumludur (masaüstü + Telegram); ikincisi reddedilir.
        if not SCREEN_LOCK.acquire(blocking=False):
            raise ScreenBusyError(t("Zaten bir bilgisayar kullanımı oturumu sürüyor."))
        stop = threading.Event()
        self._stop = stop
        self._last_escape = None
        hotkey = GlobalHotkey("escape", self._escape)
        try:
            # Kayıt başarısızsa oturum yine çalışır ama kullanıcı bunu bilmelidir.
            if not hotkey.start():
                self._emit_status(t(_ESC_UNAVAILABLE))
            if self._on_session_start is not None:
                self._on_session_start()
            yield stop, self._emit_status, self._approve
        finally:
            hotkey.stop()
            if self._on_session_end is not None:
                with suppress(Exception):
                    self._on_session_end()
            self._emit_status("")
            self._stop = None
            SCREEN_LOCK.release()
