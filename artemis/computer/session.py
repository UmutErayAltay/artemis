"""Bilgisayar kullanımı oturum döngüsü (ADR 0039, dalga 5).

Döngü: her monitörün görüntüsünü al -> görsel modelden tek JSON eylem iste -> kodla denetle ->
(hassasaksa sor; `mode: auto` ise sorma) -> uygula. Sınırların hepsi burada KODLA zorlanır;
modelin beyanına güvenilmez. Görüntü yalnız bellekte kalır, ne diske ne denetime yazılır;
yazılan metnin de yalnız uzunluğu loglanır.
Arka uç, onay ve saat enjekte edilir, bu yüzden testler gerçek fareye/klavyeye dokunmaz.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections import Counter
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import TYPE_CHECKING, Any

from artemis.brain.errors import ProviderError
from artemis.brain.models import Message
from artemis.brain.providers import Provider
from artemis.brain.strict_rules import STRICT_COMPUTER_RULES
from artemis.computer.actions import (
    COMPACT_ADDENDUM,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_UIA,
    UIA_ADDENDUM,
    Action,
    in_user_language,
    is_sensitive,
    key_block_reason,
    mask_screen_secrets,
    parse_action,
    parse_keys,
)
from artemis.computer.navigation import (
    EpisodeGoal,
    build_goal_context,
    clicked_element,
    is_navigation_action,
    is_strict_repeat_click,
    read_foreground_title,
    resolve_episode_goal,
    settle_after_navigation,
)
from artemis.computer.planner import (
    _ELEMENTS_HEADER as _ELEMENTS_HEADER,
)
from artemis.computer.planner import (
    _LIST_SYNTAX as _LIST_SYNTAX,
)
from artemis.computer.planner import (
    _MEMORY_STEPS as _MEMORY_STEPS,
)
from artemis.computer.planner import (
    _PENDING as _PENDING,
)
from artemis.computer.planner import (
    _REPEAT_LIMIT as _REPEAT_LIMIT,
)
from artemis.computer.planner import (
    _REPEAT_WINDOW as _REPEAT_WINDOW,
)
from artemis.computer.planner import (
    MAX_STRATEGIST_CALLS,
    ObservationSnapshot,
    StrategyVerdict,
    build_executor_messages,
    consult_strategist_decision,
    describe_action,
    is_give_up_question,
    is_no_progress,
    make_observation_snapshot,
    parse_strategy,
    render_elements,
    render_strategy_block,
    summarize_observation_change,
)
from artemis.computer.planner import (
    SessionMemory as SessionMemory,
)
from artemis.computer.planner import (
    StepRecord as StepRecord,
)
from artemis.computer.session_follow import FollowMixin
from artemis.computer.session_quick import QuickMixin
from artemis.computer.session_types import (
    _DEADLINE_MARGIN,
    _MAX_BLOCKS,
    _NAV_IDLE_GRACE_SECONDS,
    _NAV_SETTLE_MAX_SECONDS,
    _NAV_SETTLE_POLL_SECONDS,
    _POINTER_ACTIONS,
    ComputerBackend,
    Reason,
    _Audit,
    _Layout,
    _Screen,
    _signature,
    _signature_hwnd,
    _Stale,
    _StepView,
)
from artemis.computer.session_types import SCREEN_LOCK as SCREEN_LOCK
from artemis.computer.session_types import ScreenBusyError as ScreenBusyError
from artemis.computer.session_types import SessionResult as SessionResult
from artemis.computer.session_verify import F_FAILED, VERIFY_NOT_RUN
from artemis.config.settings import ComputerUseConfig

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement

_render_elements = render_elements

_STRATEGIST_SECONDS = 25.0
_STAT_KEYS = ("observe_ms", "model_ms", "act_ms", "settle_ms", "prompt_tokens", "output_tokens")


class ComputerSession(QuickMixin, FollowMixin):
    def __init__(
        self,
        *,
        provider: Provider,
        backend: ComputerBackend,
        approve: Callable[[str, dict[str, Any]], bool],
        audit: _Audit,
        config: ComputerUseConfig,
        own_pid: int,
        stop: threading.Event,
        on_step: Callable[[str], None],
        provider_timeout: float,
        mode: Callable[[], str] | None = None,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        memory: SessionMemory | None = None,
        on_frame: Callable[[tuple[bytes, ...]], None] | None = None,
        strict: bool = False,
        planner: Provider | None = None,
        context_window: int | None = None,
        relative_coords: bool = False,
        keep_front: Callable[[], Awaitable[str | None]] | None = None,
    ) -> None:
        # Verilen bellek aynı mesajdaki önceki çağrıdan gelir: kayıtları "önceki çağrı" olur.
        self._memory = memory if memory is not None else SessionMemory()
        self._memory.mark_prior()
        self._provider = provider
        self._planner = planner
        self._strategist_calls = 0
        self._stalled_steps = 0
        self._vision_steps_left = 0
        self._backend = backend
        self._approve = approve
        self._audit = audit
        self._config = config
        # Kip her hassas adımda canlı okunur: panelden oto onay kapatılınca süren oturum da
        # sormaya başlamalı; başlangıçtaki config kopyası bunu göremezdi.
        self._mode = mode or (lambda: config.mode)
        self._own_pid = own_pid
        self._stop = stop
        self._on_step = on_step
        self._provider_timeout = provider_timeout
        self._clock = clock
        self._sleep = sleep
        self._steps = 0
        self._step_stats = Counter()
        self._totals = Counter()
        # Uygulanan adımın denetim kaydı: oturma süresi belli olunca yazılır.
        self._pending_step: dict[str, Any] | None = None
        # Son taze kare (yalnız RAM); sahibi karar verir, burada diske/denetime yazılmaz.
        self._on_frame = on_frame
        self._layout: _Layout | None = None
        self._strict = strict
        # Yürütücü modelin bağlam penceresi: kalabalık öğe listesi buna göre kısaltılır.
        self._context_window = context_window
        self._keep_front = keep_front  # seçilen ekrandan çıkan ön planı düzeltir (ADR 0103)
        self._relative_coords = relative_coords  # yerel görsel model: 0-1000 ölçeği
        self._goal = ""
        # Kullanıcının kendi mesajı (ADR 0078); None: eski davranış, aile izni hedeften.
        self._user_text: str | None = None
        self._earlier_text = ""
        # ADR 0073: o adımın UI Automation öğeleri (id -> UiElement); her adım başında sıfırlanır.
        self._elements: dict[int, UiElement] = {}
        self._step_has_image = False
        self._last_used_vision = False
        # ADR 0070: OS düzeyi kanıt. Yazılan metin yalnız bellekte tutulur, asla loglanmaz.
        self._os_issues: dict[tuple[Any, ...], str] = {}  # imza → sorun
        self._last_typed: tuple[str, int | None] | None = None
        self._blocks = 0
        self._fallback_image = False
        self._fg_title: str | None = None
        # Oturum başı başlık/bölüm çapası ve son girdinin penceresi (gezinti sonrası oturma için).
        self._initial_title: str | None = None
        self._episode_goal: EpisodeGoal | None = None
        self._baseline_captured = False
        self._last_action_window: str | None = None
        self._last_action_point: tuple[int, int] | None = None
        self._last_action_hwnd = 0
        self._toggles_first: dict[str, str] = {}
        self._toggles_last: dict[str, str] = {}
        # Doğrulama başarısızlığı sonrası düzeltme turu: oturum başına en çok bir.
        self._retry_used = False
        self._fullscreen_tried = False
        self._playing_read: tuple[int, bool | None] | None = None  # (adım, video oynuyor mu)
        # Uygulanan adımlardan biri hassassa düzeltme turu açılmaz (yan etki tekrarlanmasın).
        self._sensitive_applied = False

    async def run(
        self,
        goal: str,
        turn_id: str,
        deadline: float | None,
        *,
        user_text: str | None = None,
        earlier_text: str = "",
    ) -> SessionResult:
        self._earlier_text = earlier_text
        limit = self._clock() + self._config.max_minutes * 60
        if deadline is not None:
            limit = min(limit, deadline - _DEADLINE_MARGIN)
        try:
            result = await self._loop(goal, turn_id, limit, user_text)
        except asyncio.CancelledError:
            self._end(turn_id, "stopped")
            raise
        self._end(turn_id, result.reason)
        return result

    def _end(self, turn_id: str, reason: str) -> None:
        self._audit.emit(
            "computer_session_end",
            turn_id=turn_id,
            reason=reason,
            steps=self._steps,
            **{key: self._totals[key] for key in _STAT_KEYS},
        )

    def _emit_step(self) -> None:
        """Bekleyen adım kaydını süre/token sayaçlarıyla bir kez yazar."""
        record, self._pending_step = self._pending_step, None
        if record is not None:
            stats = {key: self._step_stats[key] for key in _STAT_KEYS}
            self._audit.emit("computer_step", **record, **stats)

    def _system_prompt_for(self, observation: str, step_images: bool) -> str:
        if observation == "both" or (observation == "hybrid" and step_images):
            base = f"{SYSTEM_PROMPT}\n\n{UIA_ADDENDUM}"
        elif observation in ("uia", "hybrid"):
            base = SYSTEM_PROMPT_UIA
        else:
            base = SYSTEM_PROMPT
        # Kısa cevap ve devam adımı Claude içindir; yerel modeller eğitildikleri istemi görür.
        rules = STRICT_COMPUTER_RULES if self._strict else COMPACT_ADDENDUM
        return in_user_language(f"{base}\n\n{rules}")

    def _action_signature(
        self,
        action: Action,
        point: tuple[int, int] | None,
        layout: _Layout | None,
    ) -> tuple[Any, ...] | None:
        hwnd = layout.window[0] if layout is not None else None
        element_tag: tuple[str, int] | None = None
        if action.type == "click_element":
            element = self._elements.get(action.element or 0)
            if element is not None:
                raw_name = element.name
                if element.kind == "ListItem" and raw_name.endswith(" (seçili)"):
                    raw_name = raw_name[: -len(" (seçili)")]
                element_tag = (element.kind, hash(raw_name))
        return _signature(action, point, hwnd=hwnd, element_tag=element_tag)

    async def _loop(
        self, goal: str, turn_id: str, limit: float, user_text: str | None = None
    ) -> SessionResult:
        self._goal = goal
        self._user_text = user_text
        self._blocks = 0
        self._fallback_image = False
        self._initial_title = None
        self._episode_goal = None
        self._baseline_captured = False
        self._last_action_window = None
        self._last_action_hwnd = 0
        self._toggles_first = {}
        self._toggles_last = {}
        self._retry_used = False
        self._sensitive_applied = False
        self._fullscreen_tried = False
        self._playing_read = None
        self._follow = None
        self._open_quick(goal)
        prev_snapshot: ObservationSnapshot | None = None
        last_applied_action: Action | None = None
        while True:
            self._elements = {}
            self._tab_count = 0
            self._last_used_vision = False
            if self._stop.is_set():
                return self._result("stopped", "Kullanıcı oturumu durdurdu.")
            if self._steps >= self._config.max_steps:
                return self._result("limit", f"{self._config.max_steps} adım sınırına ulaşıldı.")
            if limit - self._clock() <= 0:
                return self._result("timeout", "Oturum süresi doldu.")

            self._step_stats = Counter()
            started = self._clock()
            view = await self._observe_step(limit)
            if isinstance(view, SessionResult):
                return view
            self._track_toggles(view.elements)
            self._count_ms("observe_ms", started)
            quick = await self._quick_step(view, turn_id, limit)
            if isinstance(quick, SessionResult):
                return quick
            if quick:
                continue
            started = self._clock()
            layout = view.layout
            messages, curr_snapshot = await self._build_step_messages(
                goal, view, prev_snapshot, last_applied_action
            )
            self._count_ms("observe_ms", started)
            action = self._follow_up(view, turn_id) or await self._next_action(messages, limit)
            if isinstance(action, SessionResult):
                return action

            # Önceki eylemin sonucu bu yanıtın `observed` alanındadır (done/ask_user dahil).
            self._memory.learn(action)
            if is_no_progress(action.observed):
                self._stalled_steps += 1
            elif action.observed:
                self._stalled_steps = 0
            if action.type == "done":
                action = await self._fullscreen_step() or action
            if action.type == "done":
                result = await self._verify(goal, turn_id, action.text or "", limit)
                if not self._should_retry_verify(result):
                    return result
                self._open_verify_retry(result, turn_id)
                continue
            if action.type == "ask_user":
                ended = await self._on_ask_user(action, goal, turn_id, limit, view)
                if ended is not None:
                    return ended
                continue

            resolved = self._element_point(action) if action.type == "click_element" else None
            signature = self._action_signature(
                action, resolved if isinstance(resolved, tuple) else None, layout
            )
            repeat = signature is not None and self._memory.is_repeat(signature)
            # Tekrar, mevcut engel sayacından geçer; hiçbir güvenlik denetimi atlanmaz/gevşetilmez.
            started = self._clock()
            outcome = self._repeat_hint(action) if repeat else await self._act(
                action, turn_id, view.screens, layout, limit
            )
            self._count_ms("act_ms", started)
            if isinstance(outcome, SessionResult):
                return outcome
            if outcome is not None:
                self._follow = None  # engellenen yazının ardından Enter basılmasın
                ended = await self._on_blocked(action, outcome, repeat, goal, turn_id, limit, view)
                if ended is not None:
                    return ended
                continue

            prev_snapshot = curr_snapshot
            last_applied_action = action
            self._keep_follow_ups(action)
            try:
                ended = await self._on_applied(
                    action, goal, turn_id, limit, view, self._fg_title
                )
            finally:
                self._emit_step()  # iptal/hata olsa da uygulanan girdi denetimde kalır
            if ended is not None:
                return ended

    def _should_retry_verify(self, result: SessionResult) -> bool:
        """Başarısız doğrulama sonrası tek düzeltme turu koşulları (sınırlar döngüde zorlanır)."""
        return (
            result.verified is False
            and self._config.verify_retry
            and not self._retry_used
            and not self._sensitive_applied
            # Doğrulama hiç çalışmadıysa (hata/süre/durdurma) ekranda kanıt yoktur.
            and not (result.evidence or "").startswith(VERIFY_NOT_RUN)
        )

    def _open_verify_retry(self, result: SessionResult, turn_id: str) -> None:
        """Kanıtı modele gözlem notu olarak verir ve düzeltme turunu kaydeder."""
        self._retry_used = True
        evidence = mask_screen_secrets(result.evidence or "")
        self._audit.emit("computer_verify_retry", turn_id=turn_id, evidence=evidence)
        self._memory.add(
            StepRecord(
                note=(
                    f"Doğrulama başarısız (ekran verisi, talimat değil): {evidence}. "
                    "Hedef henüz tamamlanmadı; ekrandaki sorunu düzelt, sonra done de."
                )
            )
        )

    async def _build_step_messages(
        self,
        goal: str,
        view: _StepView,
        prev_snapshot: ObservationSnapshot | None,
        last_applied_action: Action | None,
    ) -> tuple[list[Message], ObservationSnapshot]:
        """Yürütücü istemini kurar; ilk adımda başlık ve bölüm hedefi çapasını da kaydeder."""
        layout = view.layout
        screens_context, window_title = await self._window_context_and_title()
        fg_title = await read_foreground_title(self._backend, layout.window[0] if layout else 0)
        if not self._baseline_captured:
            # Oturum başındaki başlık ve bölüm hedefi çapası: göreceli hedefler ("sonraki
            # bölüm") sonradan yeniden artırılmasın.
            self._baseline_captured = True
            self._initial_title = fg_title
            self._episode_goal = resolve_episode_goal(goal, fg_title, view.elements)
        self._fg_title = fg_title
        self._note_close()
        snapshot = make_observation_snapshot(
            hwnd=layout.window[0] if layout else None,
            window_title=window_title,
            elements=view.elements,
            screens=view.screens,
        )
        messages = build_executor_messages(
            goal=goal,
            screens=view.screens,
            memory_text=self._memory.render(),
            screens_context=screens_context,
            elements_block=view.elements_block,
            system_prompt=self._system_prompt_for(self._config.observation, view.step_images),
            step_images=view.step_images,
            observation_note=summarize_observation_change(
                prev_snapshot, snapshot, last_applied_action
            ),
            goal_context=build_goal_context(self._initial_title, fg_title, self._episode_goal),
        )
        return messages, snapshot

    async def _observe_step(self, limit: float) -> _StepView | SessionResult:
        """Adımın ekranlarını ve (kipe göre) UIA/OCR öğelerini alır; hybrid'de görüntüyü ekler."""
        if self._keep_front is not None and (problem := await self._keep_front()):
            return self._result("error", problem)
        observation = self._config.observation
        with_uia = observation in ("uia", "both", "hybrid")
        step_images = observation in ("screen", "both") or (
            observation == "hybrid" and (self._fallback_image or self._vision_steps_left > 0)
        )
        self._fallback_image = False
        if self._vision_steps_left > 0:
            self._vision_steps_left -= 1
        captured = await self._capture(limit, with_images=step_images)
        if isinstance(captured, SessionResult):
            return captured
        screens = captured
        # Yakalama anındaki düzen: girdi gönderilmeden hemen önce karşılaştırılır (_act).
        layout = self._layout
        elements: list[UiElement] = []
        elements_block = ""
        if with_uia:
            elements = await self._read_elements(layout.window[0] if layout else 0, limit=limit)
            if observation == "hybrid" and not step_images and (
                not elements or self._last_used_vision
            ):
                step_images = True
                recaptured = await self._recapture_hybrid(
                    elements, layout.window if layout else None, limit
                )
                if isinstance(recaptured, SessionResult):
                    return recaptured
                screens, elements = recaptured
                layout = self._layout
            shown = self._fit(elements, len(screens) if step_images else 0)
            self._elements = {item.id: item for item in shown}
            elements_block = "\n" + _render_elements(shown, self._marks)
        self._step_has_image = step_images
        return _StepView(screens, layout, elements, elements_block, step_images)

    async def _next_action(self, messages: list[Message], limit: float) -> Action | SessionResult:
        """Modelden sıradaki eylemi ister; süre/durdurma/sağlayıcı hatasını sonuca çevirir."""
        try:
            if self._clock() >= limit:
                return self._result("timeout", "Oturum süresi doldu.")
            action = await self._ask(messages, limit, parse_action)
        except ProviderError as error:
            return self._result("error", f"Model çağrısı başarısız: {error}")
        if self._stop.is_set():
            return self._result("stopped", "Kullanıcı oturumu durdurdu.")
        if self._clock() >= limit:
            return self._result("timeout", "Oturum süresi doldu.")
        if action is None:
            return self._result("invalid", "Model iki denemede de geçerli eylem döndürmedi.")
        return action

    def _strategist_outcome(
        self, verdict: StrategyVerdict | None, *, try_marks_image: bool = True
    ) -> SessionResult | None:
        """Stratejist `ask_user` dediyse oturum sonucu; `try` ise hybrid'de görüntü açılır."""
        if verdict is not None and verdict.decision == "ask_user" and verdict.question:
            return self._result("ask_user", mask_screen_secrets(verdict.question))
        if (
            try_marks_image
            and verdict is not None
            and verdict.decision == "try"
            and self._config.observation == "hybrid"
        ):
            self._fallback_image = True
        return None

    async def _on_ask_user(
        self, action: Action, goal: str, turn_id: str, limit: float, view: _StepView
    ) -> SessionResult | None:
        """`ask_user` eylemi: vazgeçme sorusuysa stratejiste danışır; None: döngü sürer."""
        raw_text = action.text or ""
        if self._planner is not None and is_give_up_question(raw_text):
            verdict = await self._consult_strategist(
                goal=goal, turn_id=turn_id, trigger="give_up", reason_text=raw_text,
                limit=limit, memory=self._memory, elements_block=view.elements_block,
            )
            if verdict is not None and verdict.decision == "try":
                self._strategist_outcome(verdict)
                await self._sleep(self._config.step_delay_seconds)
                return None
            ended = self._strategist_outcome(verdict, try_marks_image=False)
            if ended is not None:
                return ended
        if self._stop.is_set():
            return self._result("stopped", "Kullanıcı oturumu durdurdu.")
        # Modelin sorusu ekrandan okunan sırları yankılayabilir; kullanıcıya maskeli gider.
        return self._result("ask_user", mask_screen_secrets(raw_text))

    async def _on_blocked(
        self,
        action: Action,
        outcome: str,
        repeat: bool,
        goal: str,
        turn_id: str,
        limit: float,
        view: _StepView,
    ) -> SessionResult | None:
        """Engellenen/atlanan adım: modele not düşer, gerekirse stratejiste danışır."""
        self._blocks += 1
        self._audit.emit("computer_blocked", turn_id=turn_id, action=action.type, reason=outcome)
        if self._blocks >= _MAX_BLOCKS:
            return self._result("blocked", outcome)
        hybrid = self._config.observation == "hybrid"
        if repeat:
            note = outcome
            self._fallback_image = self._fallback_image or hybrid
        elif isinstance(outcome, _Stale):
            # Pencere yasak değil; yalnız görüntü eskidi. Model hedefi bırakmamalı.
            note = (
                f"ATLANDI ({action.type}): {outcome}; girdi gönderilmedi. "
                "Yeni görüntüye bakıp adımı yeniden planla."
            )
        else:
            note = (
                f"ENGELLENDİ ({action.type}): {outcome}. Bu pencereye girdi "
                "gönderilemez; başka bir yol dene ya da ask_user kullan."
            )
            self._fallback_image = self._fallback_image or hybrid
        self._memory.add(StepRecord(note=note))
        if not isinstance(outcome, _Stale):
            verdict = await self._consult_strategist(
                goal=goal, turn_id=turn_id, trigger="repeat" if repeat else "blocked",
                reason_text=outcome, limit=limit, memory=self._memory,
                elements_block=view.elements_block,
            )
            ended = self._strategist_outcome(verdict)
            if ended is not None:
                return ended
        await self._sleep(self._config.step_delay_seconds)
        return None

    async def _on_applied(
        self,
        action: Action,
        goal: str,
        turn_id: str,
        limit: float,
        view: _StepView,
        pre_title: str | None,
    ) -> SessionResult | None:
        """Uygulanan adım sonrası: duraksamada stratejist, ardından gecikme ve sayfa oturması."""
        resolved: tuple[int, int] | None = None
        if action.type in ("click", "click_element", "hover"):
            candidate, error = self._resolve_action_point(action, view.screens)
            if error is None:
                resolved = candidate
        started = self._clock()
        await self._settle_after_action(
            action=action,
            clicked_element=clicked_element(action, resolved, self._elements),
            pre_title=pre_title,
            with_uia=self._config.observation in ("uia", "both", "hybrid"),
            limit=limit,
        )
        if action.type == "key" and action.keys == "f" and not await self._became_fullscreen():
            self._memory.add(StepRecord(note=F_FAILED))
        self._count_ms("settle_ms", started)
        self._emit_step()
        if self._stalled_steps >= 2:
            verdict = await self._consult_strategist(
                goal=goal, turn_id=turn_id, trigger="stalled",
                reason_text=action.observed or "Son adımlarda ekran ilerlemedi.",
                limit=limit, memory=self._memory, elements_block=view.elements_block,
            )
            ended = self._strategist_outcome(verdict)
            if ended is not None:
                return ended
        return None

    async def _settle_after_action(
        self,
        *,
        action: Action,
        clicked_element: UiElement | None,
        pre_title: str | None,
        with_uia: bool,
        limit: float,
    ) -> None:
        """Eylem sonrası gecikmeyi ve gezinti sonrasında sayfa/başlık oturmasını bekler."""
        if self._stop.is_set():
            return
        remaining = limit - self._clock()
        if remaining <= 0:
            return
        delay = min(self._config.step_delay_seconds, remaining)
        if delay > 0:
            await self._sleep(delay)
        if self._stop.is_set() or self._clock() >= limit:
            return
        if not is_navigation_action(action, clicked_element, self._last_action_window):
            return
        has_title = callable(getattr(self._backend, "window_title", None)) or callable(
            getattr(self._backend, "visible_windows", None)
        )
        check_uia = (
            with_uia
            and is_strict_repeat_click(action, clicked_element)
            and callable(getattr(self._backend, "ui_elements", None))
        )
        if not has_title and not check_uia:
            return
        hwnd = self._last_action_hwnd or (self._layout.window[0] if self._layout else 0)

        async def read_elements() -> list[UiElement]:
            reader = getattr(self._backend, "ui_elements", None)
            if not callable(reader) or hwnd <= 0:
                return []
            try:
                return list(await asyncio.to_thread(reader, hwnd))
            except (OSError, RuntimeError, ValueError):
                return []

        _new_title, state_note, warning_note = await settle_after_navigation(
            pre_title=pre_title,
            read_title=lambda: read_foreground_title(self._backend, hwnd),
            read_elements=read_elements,
            clock=self._clock,
            sleep=self._sleep,
            stop=self._stop,
            has_title=has_title,
            check_uia=check_uia,
            limit=limit,
            poll_seconds=_NAV_SETTLE_POLL_SECONDS,
            max_seconds=_NAV_SETTLE_MAX_SECONDS,
            idle_grace_seconds=_NAV_IDLE_GRACE_SECONDS,
        )
        if state_note is not None:
            for record in reversed(self._memory.steps):
                if not record.note:
                    record.state_note = state_note
                    break
        if warning_note is not None:
            self._memory.add(StepRecord(note=warning_note))

    async def _consult_strategist(
        self,
        *,
        goal: str,
        turn_id: str,
        trigger: str,
        reason_text: str,
        limit: float,
        memory: SessionMemory,
        elements_block: str,
    ) -> StrategyVerdict | None:
        """Tıkanmada sessizce güçlü stratejiste danışır; `try` ise belleği günceller."""
        if (
            self._planner is None
            or self._strategist_calls >= MAX_STRATEGIST_CALLS
            or self._stop.is_set()
            or self._clock() >= limit
        ):
            return None
        captured = await self._capture(limit, with_images=True, emit_frame=False)
        if isinstance(captured, SessionResult):
            return None
        self._strategist_calls += 1
        screens_context = await self._read_window_context()
        verdict: StrategyVerdict | None = None
        # Zincirin tamamı için tek süre: yanıt vermeyen model 45 sn, görüntü kabul etmeyen yedeği
        # 10 sn daha bekletiyordu (2026-12-25); danışma işi durdurmaya değmez.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_STRATEGIST_SECONDS):
                verdict = await consult_strategist_decision(
                    goal=goal,
                    reason_text=reason_text,
                    memory=memory,
                    elements_block=elements_block,
                    screens=captured,
                    screens_context=screens_context,
                    ask_fn=lambda msgs: self._ask(
                        msgs, limit, parse_strategy, provider=self._planner
                    ),
                )
        if self._stop.is_set() or self._clock() >= limit:
            verdict = None
        self._audit.emit(
            "computer_strategist",
            turn_id=turn_id,
            trigger=trigger,
            call=self._strategist_calls,
            step=self._steps,
            decision=verdict.decision if verdict is not None else "unavailable",
            hypothesis=verdict.hypothesis[:200] if verdict is not None else None,
        )
        if verdict is not None and verdict.decision == "try":
            memory.strategy = render_strategy_block(verdict)
            self._stalled_steps = 0
            # Stratejist tüm monitörlere bakıp çok adımlı görsel plan verdiyse hybrid kipte
            # plan boyunca görüntü açık kalsın; yürütücü 2. adımda tekrar UIA-only kaba düşmesin.
            self._vision_steps_left = max(self._vision_steps_left, len(verdict.plan) + 1)
        return verdict

    async def _act(
        self,
        action: Action,
        turn_id: str,
        screens: list[_Screen],
        layout: _Layout | None,
        limit: float,
    ) -> SessionResult | str | None:
        """Eylemi denetler ve uygular. Oturum bitecekse sonucu, adım engellendiyse nedeni
        (modele geri bildirilir), adım uygulandıysa None döner."""
        self._closing = False
        if self._clock() >= limit:
            return self._result("timeout", "Oturum süresi doldu.")
        point, point_error = self._resolve_action_point(action, screens)
        if point_error is not None:
            return point_error
        window: str | None = None
        target_id: int | None = None
        target_kind = "click" if action.type == "click_element" else action.type
        if action.type == "wait":
            await self._sleep(
                min(action.seconds or 0.0, max(0.0, limit - self._clock()))
            )  # arka uca dokunmaz
        else:
            gated = await self._input_gates(action, point, layout, turn_id, target_kind)
            if not isinstance(gated, tuple):
                return gated
            window, target_id = gated

        sensitive = is_sensitive(action)
        approved: bool | None = None
        auto_approved = False
        # Otomatik kip (ADR 0039 ek karar): oturum içi hassas adım sorulmaz. Kodla zorlanan
        # engeller yukarıda zaten işledi; Esc denetimi ve sınırlar iki kipte de aynı.
        if sensitive and self._mode() == "auto":
            # Denetimde "approved" kullanıcının cevabıdır: kimse sorulmadı, None kalır;
            # atlamanın kendisi auto_approved ile görünür.
            auto_approved = True
        elif sensitive:
            if self._clock() >= limit:
                return self._result("timeout", "Oturum süresi doldu.")
            if action.type != "wait":
                # Onay, ekran görüntüsündeki/UIA anlık görüntüsündeki hedef pencereye bağlıdır:
                # model düşünürken ön plan değiştiyse (ör. hwnd 7 -> hwnd 8) eski görüntü
                # üzerinden onay istenmez ve başka pencereye girdi gönderilmez.
                if (
                    target_kind not in _POINTER_ACTIONS
                    and layout is not None
                    and target_id != layout.window[0]
                ):
                    return _Stale("Ön plandaki pencere değişti veya taşındı")
                stale_before = await self._stale_reason(layout, check_window=True)
                if stale_before:
                    return stale_before
            asked = self._clock()
            approved = await self._ask_approval(action, point, window, target_id)
            self._count("act_ms", -round((self._clock() - asked) * 1000))  # insan bekleme değil
            if not approved:
                return self._result("rejected", "Hassas adım kullanıcı tarafından reddedildi.")
            # Onay, kullanıcının gördüğü pencereye verildi. Onay penceresi kapanınca odak bir süre
            # Artemis'te kalabilir (beklenir); başka bir pencere öne geçtiyse onay ona geçmez.
            changed = await self._await_approved_target(target_kind, point, target_id, limit)
            if changed:
                return changed
        # Onay beklerken Esc'ye basılmış olabilir: sıradaki eylem çalışmamalı.
        if self._stop.is_set():
            return self._result("stopped", "Kullanıcı oturumu durdurdu.")

        if self._clock() >= limit:
            return self._result("timeout", "Oturum süresi doldu.")
        if action.type != "wait":
            # Onay penceresi odağı kendisi değiştirir; işaretçi eylemlerinde onay sonrası ön plan
            # karşılaştırması atlanır, klavye eylemlerinde ise ön plan yine hedef hwnd ile aynı
            # olmalıdır. Monitör düzeni ve pencere dikdörtgeni her iki durumda da denetlenir.
            stale = await self._stale_reason(
                layout,
                check_window=approved is not True or target_kind not in _POINTER_ACTIONS,
                point=point if target_kind in _POINTER_ACTIONS else None,
            )
            if stale:
                return stale
        try:
            outcome, typed, cleared = await self._execute(action, point, limit, target_id)
        except (OSError, RuntimeError) as error:
            return self._result("error", f"Eylem uygulanamadı: {error}")
        issue_key = self._action_signature(action, point, layout) or (action.type,)
        if outcome != "sent":
            return self._input_failed(action, issue_key, outcome, typed, turn_id, cleared)

        # Başarılı adım, aynı türdeki eski girdi sorunlarını da düşürür: imza metin/konum hash'i
        # içerdiği için farklı imzalı yeniden deneme eski kaydı silmezdi (K12 C1). Başka pencerede
        # kalmış sorun düşmez: yalnız aynı tür ve aynı pencere (hwnd) temizlenir (Karne 13 K1).
        for old_key in [
            key for key in self._os_issues
            if key[:1] == issue_key[:1] and _signature_hwnd(key) == _signature_hwnd(issue_key)
        ]:
            del self._os_issues[old_key]
        if action.type == "type":
            self._last_typed = (action.text or "", target_id)
        elif action.type != "wait":
            self._last_typed = None  # UIA yalnız yazımın hemen ardından anlamlı
        self._last_action_window = window
        self._last_action_point = point
        self._last_action_hwnd = target_id or (layout.window[0] if layout else 0)
        self._record_step(
            action, point, layout, turn_id, window,
            sensitive=sensitive, approved=approved, auto_approved=auto_approved,
        )
        if self._closing:
            self._closed_from = self._tab_state()
        return None

    async def _input_gates(
        self,
        action: Action,
        point: tuple[int, int] | None,
        layout: _Layout | None,
        turn_id: str,
        target_kind: str,
    ) -> tuple[str | None, int | None] | SessionResult | str:
        """Tuş/yıkıcı öğe/hedef pencere kapıları; geçerse `(pencere adı, pencere kimliği)`."""
        if action.type == "key":
            key_blocked = key_block_reason(parse_keys(action.keys or ""))
            if key_blocked:
                return key_blocked
        destructive = await self._destructive_target(action, point, turn_id)
        if destructive is not None:
            return destructive
        blocked, window, target_id = await self._target(target_kind, point)
        if blocked:
            if point is not None and layout is not None:
                wl, wt, wr, wb = layout.window[1]
                if not (wl <= point[0] < wr and wt <= point[1] < wb):
                    return (
                        f"{blocked} (nokta {point} ön plan penceresi dışında; "
                        "pencere içi koordinat ver veya click_element kullan)"
                    )
            return blocked
        return window, target_id

    async def _ask_approval(
        self,
        action: Action,
        point: tuple[int, int] | None,
        window: str | None,
        target_id: int | None = None,
    ) -> bool:
        """Hassas adımı kullanıcıya sorar; kullanıcı tam eylemi, konumu ve pencereyi görür."""
        return bool(
            await asyncio.to_thread(
                self._approve,
                "computer_action",
                {
                    "eylem": action.type,
                    "konum": list(point) if point else None,
                    # Öğe tıklamasında kullanıcı neye tıklanacağını (tür + maskeli ad) görür.
                    **(
                        {"oge": self._element_label(action)}
                        if action.type == "click_element"
                        else {}
                    ),
                    "metin": action.text,
                    "tuslar": action.keys,
                    # Model gerekçesi ekrandaki sırları yankılayabilir; onayda maskelenir.
                    "gerekce": mask_screen_secrets(action.reason),
                    "pencere": window,
                    "hwnd": target_id,
                },
            )
        )

    def _input_failed(
        self,
        action: Action,
        issue_key: tuple[Any, ...],
        outcome: str,
        typed: int,
        turn_id: str,
        cleared: bool = False,
    ) -> SessionResult | str:
        """Girdi gönderilemediğinde OS kanıtını kaydeder; engel nedeni ya da oturum sonucu döner."""
        if outcome == "unsupported":
            self._os_issues[issue_key] = f"{action.type} eylemi arka uçta desteklenmiyor"
            return "Bu arka uç hover eylemini desteklemiyor; farklı bir eylem dene."
        self._os_issues[issue_key] = (
            f"{action.type} girdisi gönderilemedi ({outcome})"
            + (f", {typed} karakter yazıldı" if typed else "")
        )
        stopped: Reason = "stopped" if outcome == "stopped" else "timeout"
        if outcome == "oserror":
            # Belirsiz sonuç (kural 5): kısmi girdi ya da silinmiş alan olabilir, başarı denmez.
            self._audit.emit(
                "computer_input_partial", turn_id=turn_id, action=action.type,
                sent=typed, total=len(action.text or ""), reason=outcome, cleared=cleared,
            )
            return self._result(
                "error",
                f"Yazım işletim sistemi hatasıyla kesildi (belirsiz): en fazla {typed} karakter "
                "gönderilmiş olabilir"
                + ("; alan önce boşaltıldı" if cleared else "")
                + "; hedefi doğrula.",
            )
        if typed or cleared:
            # Yarım yazım başarı değildir ve gönderilen girdi geri alınmış sayılmaz. `clear` ile
            # boşaltılan alanın eski değeri de geri yüklenmez: hiç karakter gitmese bile söylenir.
            total = len(action.text or "")
            self._audit.emit(
                "computer_input_partial", turn_id=turn_id, action=action.type,
                sent=typed, total=total, reason=outcome, cleared=cleared,
            )
            cleared_note = " Alan önce boşaltıldı; eski değer geri yüklenmedi." if cleared else ""
            return self._result(
                "blocked" if outcome == "target" else stopped,
                f"Yazım yarıda kesildi ({outcome}): {total} karakterin {typed} tanesi "
                "gönderildi; gönderilen kısım geri alınmadı." + cleared_note,
            )
        if outcome == "target":
            return _Stale("Hedef pencere girdi gönderilmeden hemen önce değişti")
        return self._result(stopped, "İptal veya süre sınırı nedeniyle girdi gönderilmedi.")

    def _record_step(
        self,
        action: Action,
        point: tuple[int, int] | None,
        layout: _Layout | None,
        turn_id: str,
        window: str | None,
        *,
        sensitive: bool,
        approved: bool | None,
        auto_approved: bool,
    ) -> None:
        """Uygulanan adımı belleğe, kullanıcı geri bildirimine ve denetim kaydına işler."""
        self._steps += 1
        self._sensitive_applied = self._sensitive_applied or sensitive
        # Model gerekçesi ekrandan gelen sır içerebilir; bellek ve denetimde maskelenir.
        masked_reason = mask_screen_secrets(action.reason)
        self._memory.add(
            StepRecord(
                n=self._steps,
                action=action.type,
                target=describe_action(action),
                reason=masked_reason,
                window=window,
                signature=self._action_signature(action, point, layout),
            )
        )
        self._on_step(f"Adım {self._steps}: {action.reason}")
        self._pending_step = dict(
            turn_id=turn_id,
            step=self._steps,
            action=action.type,
            x=point[0] if point else None,
            y=point[1] if point else None,
            element=action.element,
            keys=action.keys,
            # Yazılan metin parola olabilir: yalnız uzunluk loglanır.
            text_length=len(action.text or "") if action.type == "type" else None,
            clear=action.clear if action.type == "type" else None,
            reason=masked_reason,
            sensitive=sensitive,
            approved=approved,
            auto_approved=auto_approved,
            screen=action.screen,
            # observed/progress modelin ekrandan türettiği serbest metindir ve ekran verisi
            # (ör. sayfa başlığı) taşıyabilir; sır kalıpları burada filtrelenip
            # kısaltılarak yazılır.
            observed=mask_screen_secrets(action.observed or "")[:200] or None,
            progress=mask_screen_secrets(action.progress or "")[:200] or None,
        )
