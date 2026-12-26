"""Oturumun gözlem katmanı: ekran yakalama, UIA/OCR öğeleri ve pencere bağlamı.

`ComputerSession` bu mixin'i devralır (session.py'den davranış değişmeden ayrıldı).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from artemis.computer.planner import (
    describe_screens_context,
    elements_char_budget,
    fit_elements,
    monitor_index_for_rect,
    ordinal_marks,
)
from artemis.computer.session_core import SessionCore
from artemis.computer.session_types import _MIN_INTERACTIVE_UIA, SessionResult, _Layout, _Screen

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement


def _select_monitor_rects(
    monitor_rects: list[tuple[int, int, int, int]],
    window: tuple[int, tuple[int, int, int, int]] | None,
    fg_pid: int | None,
    own_pid: int,
    screen: int = 0,
) -> list[tuple[int, int, int, int]]:
    """Çoklu monitörde ön plan penceresinin ya da seçilen (`screen`) monitörü döndürür."""
    if not monitor_rects:
        return []
    if 0 < screen <= len(monitor_rects):
        return [monitor_rects[screen - 1]]
    if len(monitor_rects) == 1 or window is None or fg_pid == own_pid:
        return [monitor_rects[0]]
    index = monitor_index_for_rect(window[1], monitor_rects)
    return [monitor_rects[index - 1]]


class ObservationMixin(SessionCore):
    """Ön plan penceresini ve ekranları okuyan yardımcılar."""

    def _fit(self, elements: list[UiElement], images: int) -> list[UiElement]:
        """Listeyi modelin bağlam penceresine sığdırır; kırpma denetime yazılır."""
        self._tab_count = sum(item.kind == "TabItem" for item in elements)
        budget = elements_char_budget(self._context_window, images)
        shown = fit_elements(elements, self._goal, budget)
        self._marks = ordinal_marks(elements, f"{self._goal} {self._user_text or ''}")
        if len(shown) < len(elements):
            self._audit.emit("computer_elements_trimmed", total=len(elements), shown=len(shown))
        return shown

    async def _window_context_and_title(self) -> tuple[str, str]:
        """Görünür pencere listesini ve ön plan pencere başlığını döndürür."""
        reader = getattr(self._backend, "visible_windows", None)
        layout = self._layout
        if not callable(reader) or layout is None:
            return "", ""
        try:
            windows = list(await asyncio.to_thread(reader))
        except (OSError, RuntimeError):
            return "", ""
        if self._config.screen:  # öbür ekranın pencereleri modeli oraya geçmeye çağırmasın
            windows = [
                win for win in windows
                if monitor_index_for_rect(win.rect, layout.monitors) == self._config.screen
            ]
        fg_hwnd = layout.window[0]
        title = next((win.title for win in windows if win.hwnd == fg_hwnd), "")
        if not title and windows:
            title = windows[0].title
        ctx = describe_screens_context(layout.monitors, layout.window, windows, self._own_pid)
        return ctx, title

    async def _read_window_context(self) -> str:
        """Görünür pencere listesini ekrana ve tam ekran durumuna göre biçimlendirir."""
        ctx, _title = await self._window_context_and_title()
        return ctx

    async def _read_bounded(self, limit: float, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Engelleyen UIA/OCR okumasını kalan süre ve Esc ile sınırlar; vazgeçilirse `[]` döner.

        İş parçacığı öldürülemez: arka planda biter, sonucu atılır. Ama oturum süresi dolmuş ya
        da Esc basılmış bir turda okumanın bitmesi beklenmez (hata dışarıda yakalanır).
        """
        task = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kwargs))
        while not task.done():
            remaining = limit - self._clock()
            if self._stop.is_set() or remaining <= 0:
                # Sahipsiz kalan işin hatası "retrieved" uyarısı üretmesin.
                task.add_done_callback(lambda done: done.cancelled() or done.exception())
                return []
            await asyncio.wait({task}, timeout=min(0.1, remaining))
        return task.result()

    async def _read_vision_elements(
        self, hwnd: int, start_id: int, *, limit: float
    ) -> list[UiElement]:
        """UIA yetersiz kaldığında Windows OCR ile görsel öğe listesi çıkarır."""
        # Süre dolduysa veya Esc basıldıysa engelleyici thread işi başlatılmaz.
        if self._stop.is_set() or self._clock() >= limit:
            return []
        reader = getattr(self._backend, "vision_elements", None)
        try:
            if reader is not None:
                return list(await self._read_bounded(limit, reader, hwnd, start_id))
            from artemis.computer.vision_elements import vision_elements

            return list(
                await self._read_bounded(limit, vision_elements, hwnd, start_id=start_id)
            )
        except (OSError, RuntimeError, ValueError):
            return []

    async def _read_elements(self, hwnd: int, *, limit: float) -> list[UiElement]:
        """Ön plan penceresinin UIA öğelerini okur; azsa görsel OCR öğeleriyle tamamlar."""
        if hwnd <= 0:
            return []
        # Süre dolduysa veya Esc basıldıysa UIA/OCR okuma iş parçacığı başlatılmaz.
        if self._stop.is_set() or self._clock() >= limit:
            return []
        reader = getattr(self._backend, "ui_elements", None)
        elements: list[UiElement] = []
        if reader is not None:
            try:
                elements = list(await self._read_bounded(limit, reader, hwnd))
            except (OSError, RuntimeError, ValueError):
                elements = []
        self._last_used_vision = False
        interactive_count = sum(1 for item in elements if item.interactive)
        if interactive_count < _MIN_INTERACTIVE_UIA:
            visual = await self._read_vision_elements(
                hwnd, start_id=len(elements) + 1, limit=limit
            )
            if visual:
                self._last_used_vision = True
                self._audit.emit(
                    "computer_vision_fallback",
                    hwnd=hwnd,
                    uia_count=len(elements),
                    vision_count=len(visual),
                )
                elements.extend(visual)
        return elements

    async def _capture(
        self, limit: float, *, with_images: bool = True, emit_frame: bool = True
    ) -> list[_Screen] | SessionResult:
        """Her monitörün taze görüntüsünü (ya da `with_images=False` iken yalnız düzenini) alır."""
        try:
            # Her monitör ayrı görüntü: sanal masaüstünü tek görüntüye küçültmek
            # yazıyı okunmaz yapardı (ADR 0039 ek karar).
            screens: list[_Screen] = []
            monitor_rects = await asyncio.to_thread(self._backend.monitors)
            self._layout = None
            try:
                window = await asyncio.to_thread(self._backend.foreground_window)
                self._layout = _Layout(list(monitor_rects), window)
            except (OSError, RuntimeError):
                # Düzen kaydedilemedi: _act bunu "doğrulanamadı" sayıp girdi göndermez.
                pass
            if with_images:
                # Geç yükleme: png numpy ister; numpy yalnız ses/hafıza ekleriyle gelir ve araç
                # keşfi bu modülü içe aktardığı için üstte yüklense temel kurulum çökerdi.
                from artemis.computer.png import screenshot_png

                fg_pid: int | None = None
                if self._config.active_monitor_only and len(monitor_rects) > 1:
                    try:
                        _, fg_pid = await asyncio.to_thread(self._backend.foreground_process)
                    except (OSError, RuntimeError):
                        fg_pid = None
                capture_rects = (
                    _select_monitor_rects(
                        monitor_rects,
                        self._layout.window if self._layout else None,
                        fg_pid,
                        self._own_pid,
                        self._config.screen,
                    )
                    if self._config.active_monitor_only and len(monitor_rects) > 1
                    else monitor_rects
                )
                for left, top, width, height in capture_rects:
                    if self._clock() >= limit:
                        return self._result("timeout", "Oturum süresi doldu.")
                    if self._stop.is_set():
                        return self._result("stopped", "Kullanıcı oturumu durdurdu.")
                    buffer, width, height = await asyncio.to_thread(
                        self._backend.capture, left, top, width, height
                    )
                    # PNG sıkıştırma ana döngüyü bloklamasın (Esc/iptal gecikmesin).
                    png, shot_size = await asyncio.to_thread(
                        screenshot_png, buffer, width, height, self._config.screenshot_width
                    )
                    if self._relative_coords:
                        # Qwen3-VL noktayı, piksel istense de 0-1000 ölçeğinde verir (ölçüm
                        # 2026-12-23: eğitilmemiş model piksel ölçeğinde 4/69, bu ölçekte 19/69).
                        shot_size = (1000, 1000)
                    screens.append(_Screen((left, top), (width, height), shot_size, png))
            else:
                for left, top, width, height in monitor_rects:
                    screens.append(_Screen((left, top), (width, height), (width, height), b""))
        except ImportError:
            return self._result(
                "error", "Ekran görüntüsü için numpy gerekli (`pip install numpy`)."
            )
        except (OSError, RuntimeError, ValueError) as error:
            return self._result("error", f"Ekran görüntüsü alınamadı: {error}")
        if not screens:
            return self._result("error", "Ekran bulunamadı.")
        if with_images and emit_frame and self._on_frame is not None:
            # Bütün monitörler gider: model hepsini görür, kullanıcı da hepsini görmeli.
            self._on_frame(tuple(screen.png for screen in screens))
        return screens

    async def _recapture_hybrid(
        self, elements: list[UiElement], prev_window: Any, limit: float
    ) -> tuple[list[_Screen], list[UiElement]] | SessionResult:
        """Hybrid yeniden yakalamada pencere değişmişse UIA öğelerini yeni pencereye eşitler."""
        captured = await self._capture(limit, with_images=True)
        if isinstance(captured, SessionResult):
            return captured
        cur_window = self._layout.window if self._layout else None
        if prev_window is None or cur_window is None or cur_window != prev_window:
            elements = await self._read_elements(
                cur_window[0] if cur_window else 0, limit=limit
            )
        return captured, elements
