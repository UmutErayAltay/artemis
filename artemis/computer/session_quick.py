"""Oturumun modelsiz yolu: kalıba uyan adım koddan gider, sonucu Windows'tan okunur (ADR 0104).

Girdi modelin adımlarıyla aynı kapılardan (`_act`) geçer. Kod sonucu göremezse "bitti" denmez:
yinelenmesi zararsız işlerde model devralır, öbürlerinde doğrulanamadığı söylenir.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from artemis.computer.actions import Action, mask_screen_secrets
from artemis.computer.navigation import BROWSER_PROCESSES, read_foreground_title
from artemis.computer.planner import StepRecord
from artemis.computer.quick import Quick, find_tab, read_quick, shows_tab, tab_strip
from artemis.computer.session_types import SessionResult, _Layout, _Screen, _StepView
from artemis.computer.session_verify import F_FAILED, VerifyMixin

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement

# Model aynı işi yeniden deneyebilir; öbürlerinde (yeni sekme, geri) iki kez yapılmış olurdu.
_MODEL_MAY_RETRY = frozenset({"tab", "fullscreen", "windowed", "play"})
_SETTLE_SECONDS = 2.0
_POLL_SECONDS = 0.15


class QuickMixin(VerifyMixin):
    _quick: list[Quick]
    _quick_rest: bool  # kalıba uymayan kısım var: işi model bitirir
    _quick_silent: asyncio.Task[bool | None] | None  # oturum başında video oynuyor muydu
    _act: Callable[..., Awaitable[SessionResult | str | None]]
    _emit_step: Callable[[], None]

    def _open_quick(self, goal: str) -> None:
        self._quick, self._quick_rest = read_quick(goal)
        self._quick_silent = None
        if any(step.kind == "play" for step in self._quick):
            # Modelin ilk çağrısı sürerken okunur, süre eklemez.
            self._quick_silent = asyncio.ensure_future(self._media(0.0))

    async def _media(self, wait: float) -> bool | None:
        reader = getattr(self._backend, "media_playing", None)
        if not callable(reader):
            return None
        try:
            state: bool | None = await asyncio.to_thread(reader, wait=wait)
        except (OSError, RuntimeError):
            return None
        return state

    async def _quick_step(
        self, view: _StepView, turn_id: str, limit: float
    ) -> SessionResult | bool:
        """Sıradaki kalıp işi yapar. True: yeniden bak; False: karar modelin; sonuç: iş bitti."""
        if not self._quick or not view.elements:  # liste yoksa ne sekme ne odak bilinir
            return False
        exe = await self._browser()
        hwnd = view.layout.window[0] if view.layout else 0
        if exe is None or not hwnd:
            self._leave_to_model()
            return False
        while self._quick:
            step = self._quick[0]
            if step.app not in ("", "tarayici") and step.app not in exe:
                self._leave_to_model()
                return False
            if await self._already(step):
                self._quick.pop(0)
                continue
            if step.tried or step.kind == "play":
                return False
            target = find_tab(step, view.elements) if step.kind == "tab" else None
            action = self._quick_action(step, target)
            if action is None:
                return False
            step.tried = True
            title = self._fg_title = await read_foreground_title(self._backend, hwnd)
            outcome = await self._quick_input(action, turn_id, view.screens, view.layout, limit)
            if isinstance(outcome, SessionResult):
                return outcome
            if outcome is not None:
                self._audit.emit(
                    "computer_blocked", turn_id=turn_id, action=action.type, reason=outcome
                )
                self._leave_to_model()
                return True
            seen = await self._took_effect(step, target, title, view.elements, hwnd, limit)
            if self._stop.is_set():
                return self._result("stopped", "Kullanıcı oturumu durdurdu.")
            if not seen:
                if step.kind in _MODEL_MAY_RETRY:
                    if step.keys == "f":
                        self._memory.add(StepRecord(note=F_FAILED))
                    return True
                if len(self._quick) == 1 and not self._quick_rest:
                    return self._quick_end(turn_id, action.reason, seen=False)
                self._memory.add(StepRecord(
                    note="Son tuş gönderildi ama etkisi görülmedi; ekranda olduysa yineleme."
                ))
                self._leave_to_model()
                return True
            self._quick.pop(0)
            if self._quick or self._quick_rest:
                return True  # ekran değişti: sıradaki iş taze listeyle yapılır
        if self._quick_rest:
            return False
        return self._quick_end(turn_id, "İstenen durum pencereden okundu", seen=True)

    def _leave_to_model(self) -> None:
        self._quick, self._quick_rest = [], True

    def _quick_end(self, turn_id: str, evidence: str, *, seen: bool) -> SessionResult:
        if not seen:
            evidence = f"{evidence}; ekranda değişiklik görülmedi"
        self._audit.emit(
            "computer_verify", turn_id=turn_id, verified=seen, evidence=evidence,
            os_check="ok" if seen else "unknown", source="code",
        )
        return SessionResult("done", "", self._steps, seen, evidence)

    async def _browser(self) -> str | None:
        try:
            exe, _ = await asyncio.to_thread(self._backend.foreground_process)
        except (OSError, RuntimeError):
            return None
        name = exe.replace("\\", "/").rsplit("/", 1)[-1].casefold()
        return name if name in BROWSER_PROCESSES else None

    async def _already(self, step: Quick) -> bool:
        """İş zaten olmuş mu (model yapmış ya da baştan öyle)."""
        if step.kind in ("fullscreen", "windowed"):
            return await self._is_fullscreen() is (step.kind == "fullscreen")
        if step.kind != "play" or not self._steps or self._quick_silent is None:
            return False
        return await self._quick_silent is False and await self._media(1.5) is True

    def _quick_action(self, step: Quick, tab: UiElement | None) -> Action | None:
        if step.kind == "tab":
            if tab is None or tab.id not in self._elements:
                return None
            name = mask_screen_secrets(tab.name)[:80]
            return Action(type="click_element", element=tab.id, reason=f"{name} sekmesini açıyorum")
        if step.keys == "f":
            # Yazı alanı odaktaysa "f" metne yazılırdı.
            typing = any(
                e.focused and e.kind in ("Edit", "ComboBox") for e in self._elements.values()
            )
            if typing:
                return None
            self._fullscreen_tried = True
        reasons = {
            "new_tab": "Yeni sekme açıyorum", "fullscreen": "Tam ekran yapıyorum",
            "windowed": "Tam ekrandan çıkıyorum", "page_key": "Sayfayı kaydırıyorum",
        }
        return Action(type="key", keys=step.keys, reason=reasons.get(step.kind, "Sayfa geçiyorum"))

    async def _quick_input(
        self, action: Action, turn_id: str, screens: list[_Screen], layout: _Layout | None,
        limit: float,
    ) -> SessionResult | str | None:
        started = self._clock()
        try:
            return await self._act(action, turn_id, screens, layout, limit)
        finally:
            self._count_ms("act_ms", started)
            self._emit_step()

    async def _took_effect(
        self, step: Quick, tab: UiElement | None, title: str | None,
        before: list[UiElement], hwnd: int, limit: float,
    ) -> bool:
        """İşin sonucu Windows'tan okunur; en çok `_SETTLE_SECONDS` beklenir."""

        async def changed() -> bool:
            if step.kind in ("fullscreen", "windowed"):
                return await self._is_fullscreen() is (step.kind == "fullscreen")
            now = await read_foreground_title(self._backend, hwnd)
            if tab is not None:
                return shows_tab(now, tab.name)
            return step.kind != "page_key" and now is not None and now != title

        end = min(limit, self._clock() + _SETTLE_SECONDS)
        while not self._stop.is_set():
            if step.kind == "page_key" or self._clock() >= end:
                break
            if await changed():
                return True
            await self._sleep(_POLL_SECONDS)
        if step.kind not in ("page_key", "new_tab") or self._stop.is_set():
            return False
        # Başlığı değişmeyen iş (boş sekmeden boş sekme, kaydırma) öğe listesinden görülür.
        await self._sleep(self._config.step_delay_seconds)
        after = await self._read_elements(hwnd, limit=limit)
        if step.kind == "new_tab":
            return len(tab_strip(after)) > len(tab_strip(before)) > 0
        return _scrolled(before, after)


def _scrolled(before: list[UiElement], after: list[UiElement]) -> bool:
    """Aynı öğe dikeyde yer değiştirdi mi; değişen yazı (video saati) kaydırma sayılmaz."""
    places = {(e.kind, e.name): e.rect[1] for e in before}
    return any(
        abs(places.get((e.kind, e.name), e.rect[1]) - e.rect[1]) > 10 for e in after if e.name
    )
