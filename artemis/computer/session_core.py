"""Oturum mixin'lerinin paylaştığı durum bildirimleri (session.py'den ayrıldı).

`ComputerSession.__init__` bu alanları doldurur; mixin'ler yalnız tip bilgisi için bildirir.
"""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from artemis.computer.session_types import ComputerBackend, Reason, SessionResult, _Audit, _Layout
from artemis.config.settings import ComputerUseConfig

if TYPE_CHECKING:
    from artemis.computer.planner import SessionMemory
    from artemis.computer.windows import UiElement


class SessionCore:
    """Oturum durumu alanları ve sonuç üreticisi; tek davranışı `_result`."""

    _backend: ComputerBackend
    _audit: _Audit
    _config: ComputerUseConfig
    _own_pid: int
    _context_window: int | None = None
    _goal: str = ""
    _fg_title: str | None = None
    _marks: dict[int, str] = {}  # noqa: RUF012 - `_fit` örnekte yeniden atar
    _stop: threading.Event
    _clock: Callable[[], float]
    _sleep: Callable[[float], Awaitable[None]]
    _on_frame: Callable[[tuple[bytes, ...]], None] | None
    _layout: _Layout | None
    _user_text: str | None
    _earlier_text: str = ""
    _elements: dict[int, UiElement]
    _memory: SessionMemory
    _tab_count: int = 0  # kırpılmamış listedeki sekmeler; 0: sayılamıyor
    _strict: bool = False  # yerel/Claude dışı model: eğitildiği istemi görür
    _closing: bool = False  # sıradaki girdi sekme/pencere kapatıyor (`_may_close`)
    _closed_from: tuple[int, str | None, int] | None = None  # kapatmadan önceki pencere
    _step_has_image: bool
    _relative_coords: bool = False
    _last_used_vision: bool
    _steps: int
    _mode: Callable[[], str]

    def _result(self, reason: Reason, summary: str) -> SessionResult:
        return SessionResult(reason, summary, self._steps)
