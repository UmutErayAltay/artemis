"""Oturum sonu doğrulaması ve model çağrısı (session.py'den davranış değişmeden ayrıldı).

`done` sonrası doğrulama modeli, OS kanıtı ve kural tabanlı vetolar (bölüm hedefi, onay
kutusu/anahtar durumu, alan değeri) burada birleşir. Birleşik karar yalnız veto eder:
başarısız doğrulamayı asla başarıya çevirmez.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from artemis.brain.errors import ProviderError
from artemis.brain.models import Message
from artemis.brain.providers import Provider
from artemis.computer.actions import mask_screen_secrets, parse_verdict
from artemis.computer.navigation import (
    EpisodeGoal,
    build_verify_context,
    check_episode_goal,
    describe_toggle_changes,
    read_foreground_title,
    toggle_states,
)
from artemis.computer.planner import SessionMemory, build_verify_messages, render_elements
from artemis.computer.session_observe import ObservationMixin
from artemis.computer.session_types import _RETRY_PROMPT, SessionResult
from artemis.computer.verify_rules import (
    check_field_value_rule,
    check_toggle_rules,
    parse_field_value_intents,
)

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement


# Doğrulama hiç çalışamadıysa kanıt bu önekle başlar; düzeltme turu (session.py) buna bakar.
VERIFY_NOT_RUN = "Doğrulama çalışamadı"


class VerifyMixin(ObservationMixin):
    """`done` doğrulaması, OS kanıtı ve (yeniden denemeli) model çağrısı."""

    _provider: Provider
    _provider_timeout: float
    _memory: SessionMemory
    _os_issues: dict[tuple[Any, ...], str]
    _last_typed: tuple[str, int | None] | None
    _episode_goal: EpisodeGoal | None
    _initial_title: str | None
    _toggles_first: dict[str, str]
    _toggles_last: dict[str, str]

    def _track_toggles(self, elements: list[UiElement]) -> None:
        """Onay kutularının oturumda ilk görülen ve son durumunu tutar (doğrulama kanıtı)."""
        for name, state in toggle_states(elements).items():
            self._toggles_first.setdefault(name, state)
            self._toggles_last[name] = state

    async def _verify(self, goal: str, turn_id: str, done_text: str, limit: float) -> SessionResult:
        """`done` sonrası taze görüntüyle (ya da `uia` kipinde öğe listesiyle) sonucu doğrular.

        Doğrulama çalışamazsa (sağlayıcı hatası, süre, Esc) oturum nedeni "error" olmaz: iş
        zaten yapılmış olabilir, yalnız doğrulanamamıştır.
        """
        verdict, elements, verify_title = await self._verify_with_model(
            goal, done_text, limit
        )
        os_ok, os_text = await self._os_check(limit, ask_ui=verdict[0], goal=goal)
        # Bölüm hedefi, onay kutusu ve alan değeri kuralları yalnız veto eder: başarısız
        # doğrulamayı asla başarıya çevirmez; kanıt eksik/belirsizse görüş bildirmez (None).
        goal_ok, goal_text = check_episode_goal(
            self._episode_goal, self._initial_title, elements, verify_title
        )
        if verdict[1].startswith(VERIFY_NOT_RUN):
            toggle_ok: bool | None = None
            toggle_text = ""
            field_ok: bool | None = None
            field_text = ""
        else:
            toggle_ok, toggle_text = check_toggle_rules(
                goal, self._toggles_first, self._toggles_last
            )
            field_ok, field_text = check_field_value_rule(goal, elements)
        vetoes = [
            text
            for ok, text in (
                (goal_ok, goal_text),
                (toggle_ok, toggle_text),
                (field_ok, field_text),
            )
            if ok is False and text
        ]
        combined_ok = verdict[0] and os_ok is not False and not vetoes
        if vetoes:
            os_state = "contradiction"
            joined = "; ".join(vetoes)
            os_detail = joined if os_ok is None else f"{os_text}; {joined}"
        else:
            os_state = "unknown" if os_ok is None else "ok" if os_ok else "contradiction"
            os_detail = os_text
        verdict = (combined_ok, f"{verdict[1]} | OS: {os_detail}")
        self._audit.emit(
            "computer_verify", turn_id=turn_id, verified=verdict[0], evidence=verdict[1],
            os_check=os_state,
        )
        # "Bitti" notu da modelin ekrandan aktardığı metin olabilir; kanıtla aynı süzgeçten geçer.
        note = mask_screen_secrets(done_text)
        return SessionResult("done", note, self._steps, verdict[0], verdict[1])

    async def _verify_with_model(
        self, goal: str, done_text: str, limit: float
    ) -> tuple[tuple[bool, str], list[UiElement], str | None]:
        """Taze gözlemle doğrulama modeline sorar; `((onay, kanıt), öğeler, başlık)` döner."""
        failed = f"{VERIFY_NOT_RUN}: süre doldu ya da durduruldu."
        if self._stop.is_set() or self._clock() >= limit:
            return (False, failed), [], None
        observation = self._config.observation
        with_images = observation in ("screen", "both")
        captured = await self._capture(limit, with_images=with_images)
        if isinstance(captured, SessionResult):
            return (False, f"{VERIFY_NOT_RUN}: {captured.summary}"), [], None
        elements_list: list[UiElement] | None = None
        if observation == "hybrid":
            hwnd = self._layout.window[0] if self._layout else 0
            elements_list = await self._read_elements(hwnd, limit=limit)
            # OCR fallback kullanıldıysa (_last_used_vision) UIA yetersizdi; doğrulama
            # _loop gibi taze ekran görüntüsünü de eklemelidir.
            if not elements_list or self._last_used_vision:
                with_images = True
                recaptured = await self._recapture_hybrid(
                    elements_list, self._layout.window if self._layout else None, limit
                )
                if isinstance(recaptured, SessionResult):
                    return (False, f"{VERIFY_NOT_RUN}: {recaptured.summary}"), [], None
                captured, elements_list = recaptured
        hwnd = self._layout.window[0] if self._layout else 0
        verify_title = await read_foreground_title(self._backend, hwnd)
        context_block = build_verify_context(
            await self._read_window_context(),
            self._initial_title,
            verify_title,
            self._episode_goal,
            self._memory.steps,
        )
        if elements_list is None and (not with_images or observation in ("both", "hybrid")):
            elements_list = await self._read_elements(hwnd, limit=limit)
        elements = elements_list or []
        if elements:
            self._track_toggles(elements)
        toggle_changes = describe_toggle_changes(self._toggles_first, self._toggles_last)
        if toggle_changes:
            context_block = "\n".join(p for p in (context_block, toggle_changes) if p)
        if with_images:
            messages = build_verify_messages(
                goal=goal,
                done_text=done_text,
                screens=captured,
                elements_block=(
                    "\n" + render_elements(elements) if observation in ("both", "hybrid") else ""
                ),
                with_images=True,
                elements=[],
                context_block=context_block,
            )
        else:
            messages = build_verify_messages(
                goal=goal,
                done_text=done_text,
                screens=(),
                elements_block="",
                with_images=False,
                elements=elements,
                context_block=context_block,
            )
        try:
            parsed = await self._ask(messages, limit, parse_verdict)
        except ProviderError as error:
            return (
                (False, f"{VERIFY_NOT_RUN}: model çağrısı başarısız ({error})."),
                elements,
                verify_title,
            )
        if self._stop.is_set() or self._clock() >= limit:
            # Esc/süre sonrası gelen "evet" kullanıcının durdurduğu bir oturumu
            # başarılı göstermesin.
            return (False, failed), elements, verify_title
        if parsed is None:
            return (
                (False, f"{VERIFY_NOT_RUN}: model geçerli yanıt vermedi."),
                elements,
                verify_title,
            )
        return (parsed.verified, parsed.evidence), elements, verify_title

    async def _os_check(
        self, limit: float, *, ask_ui: bool, goal: str = ""
    ) -> tuple[bool | None, str]:
        """OS kanıtı (ADR 0070): girdi sonuçları ve yazımda odaktaki alan. Modelin "hayır"ını
        "evet" yapmaz; yalnız "evet"i geri çevirebilir. None: doğrulanamadı."""
        if self._os_issues:
            return False, f"çelişki: {next(iter(self._os_issues.values()))}"
        if not ask_ui or self._last_typed is None or self._stop.is_set():
            return None, "doğrulanamadı"
        text, target_id = self._last_typed
        remaining = limit - self._clock()
        if not text or target_id is None or remaining <= 0:
            return None, "doğrulanamadı"
        try:
            window = await asyncio.to_thread(self._backend.foreground_window)
            if window[0] != target_id:
                return None, "doğrulanamadı"
            found = await asyncio.to_thread(
                self._backend.focused_value_contains, text, min(3.0, remaining)
            )
        except (OSError, RuntimeError):
            return None, "doğrulanamadı"
        if found is None:
            return None, "doğrulanamadı"
        if not found:
            return False, "çelişki: odaktaki alanda yazılan metin bulunamadı"
        # Hedefte tek bir açık tırnak içi değer varsa ve yazılan metinden farklıysa,
        # odaktaki alanın hedefteki değeri içerip içermediğini de UIA ile doğrula.
        field_intents = parse_field_value_intents(goal)
        if len(field_intents) == 1:
            expected = field_intents[0].expected_value
            if expected and expected != text:
                rem = limit - self._clock()
                if rem > 0 and not self._stop.is_set():
                    try:
                        expected_found = await asyncio.to_thread(
                            self._backend.focused_value_contains, expected, min(3.0, rem)
                        )
                    except (OSError, RuntimeError):
                        expected_found = None
                    if expected_found is False:
                        return False, "çelişki: odaktaki alanda hedefteki beklenen metin bulunamadı"
        return True, "doğrulandı"

    async def _ask[T](
        self,
        messages: list[Message],
        limit: float,
        parse: Callable[[str], T],
        *,
        provider: Provider | None = None,
    ) -> T | None:
        """Modelden eylem/karar ister; bozuksa YENİ görüntü almadan bir kez yeniden dener."""
        target = provider or self._provider
        for attempt in range(2):
            timeout = min(self._provider_timeout, limit - self._clock())
            if timeout <= 0 or self._stop.is_set():
                return None
            completion = await target.complete(messages, [], timeout=timeout)
            try:
                return parse(completion.content)
            except ValueError as error:
                if attempt:
                    return None
                messages.append(Message(role="assistant", content=completion.content))
                # Neden geçersiz olduğunu söylemezsek model aynı hatayı tekrarlıyor.
                messages.append(Message(role="user", content=f"{error}\n{_RETRY_PROMPT}"))
        return None
