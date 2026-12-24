"""Bilgisayar kipi: ekran Artemis'teyken her söz doğrudan görsel modele giden bir adımdır.

"One Piece sekmesini aç" → "animeyi başlat" → "tam ekrana al". Metin modeli araya girmez: hedefi
yeniden yazıyor, isteği soruya çeviriyor ve tur başına 10+ sn ekliyordu (2026-12-24). Komut
`computer_use` çağrısı olarak yine SafetyGate'ten geçer; onay ve engel kuralları değişmez.
Kip yalnız masaüstünde vardır, kullanıcı açar, komut gelmezse kendiliğinden kapanır.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal

from artemis.brain.agent_loop import (
    RunResult,
    _OuterTaskCancelled,
    _TurnCancelled,
    _wait_for_turn,
)
from artemis.brain.conversation import ToolExchange, TurnRecord
from artemis.brain.models import Message, ToolCall
from artemis.brain.ollama_options import unload_local_models
from artemis.computer.planner import SessionMemory, StepRecord
from artemis.config.work_profile import effective_settings_for_profile
from artemis.i18n import t
from artemis.safety.gate import TurnState
from artemis.tools.base import ToolResult

if TYPE_CHECKING:
    from artemis.brain.agent_loop import AgentLoop

IDLE_SECONDS = 300.0
MAX_COMMAND_WORDS = 15  # uyandırma sözcüğü olmadan gelen daha uzun söz komut değil, konuşmadır

Kind = Literal["on", "off", "stop", "act"]

_FOLD = str.maketrans("ıöüşçğâîû", "iouscgaiu")
_ASK = r"(?:sana|sene|[iu]n(?:[iu]z)?|[iu]ver(?:sene)?|[aeiu]?r m[iu]s[iu]n(?:[iu]z)?|alim|elim)?"
_ON = re.compile(
    r"^\W*(?:(?:artemis|tamam|hadi|simdi|lutfen)\W+)*(?:"
    rf"(?:bilgisayar|ekran)(?:i|in)?\s+kontrol(?:u|unu)?\s+(?:et|ed|al|ele al|devral){_ASK}|"
    rf"kontrol(?:u|unu)\s+(?:al|ele al|devral){_ASK}|"
    r"(?:bilgisayar|ekran|kontrol|yonlendirme)\s+(?:kontrol[u]?\s+)?(?:kip|mod)(?:i|u|ini|unu|ine|una)?"
    rf"\s+(?:ac|gec|baslat){_ASK})(?!\w)\W*(?:(?:ve|sonra|ardindan)\s+)*"
)
_OFF = re.compile(
    r"(?:(?:artemis|tamam|hadi|simdi|artik)\W+)*(?:"
    rf"(?:bilgisayar(?:i|in)?\s+|ekran(?:i|in)?\s+)?(?:kontrol(?:u|unu)?\s+)?birak{_ASK}|bitti|"
    r"(?:bilgisayar|ekran|kontrol|yonlendirme)\s+(?:kontrol[u]?\s+)?(?:kip|mod)(?:i|u|ini|unu|inden|undan)?"
    rf"\s+(?:kapat|cik|bitir){_ASK})(?:\W+(?:artemis|tesekkurler|sagol))*"
)
_STOP = re.compile(r"(?:(?:artemis|tamam|hayir)\W+)*(?:dur|bekle|iptal|vazgec|yapma|stop)(?: dur)?")
_VERBS = (
    "ac|baslat|oynat|izle|izlet|durdur|duraklat|surdur|kapat|tikla|bas|gir|gec|gecir|git|getir|don|"
    "dondur|bul|ara|arat|yaz|sec|kaydir|in|cik|sar|al|buyut|kucult|indir|yukselt|artir|azalt|kis|"
    "yenile|kaydet|gonder|isaretle|doldur|surukle|kopyala|yapistir|goster|gizle|atla|devam et|"
    "click|open|close|play|pause|scroll|press|type"
)
_COMMAND = re.compile(
    rf"(?<!\w)(?:(?:{_VERBS}){_ASK}|tam ekran|(?:sonraki|onceki)\s+\w+|"
    r"(?:biraz |daha )*(?:geri|ileri|asagi|yukari))(?!\w)"
)
_NEGATED = re.compile(rf"(?<!\w)(?:{_VERBS})(?:[iu]?[ln])?m[ae](?:yin(?:iz)?|sana|sene)?(?=\W*$)")
_QUESTION = re.compile(
    r"\?\s*$|(?<!\w)(?:nedir|neden|niye|nicin|nasil|kac|kim|ne zaman|hava|hatirlat\w*)(?!\w)"
)

_EDGES = " \t.,;:!?…-"


def _fold(text: str) -> str:
    """Küçük harf, Türkçe harfsiz ve aynı uzunlukta: eşleşme yeri özgün metinde de geçerlidir."""
    return text.replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)


def is_command(text: str) -> bool:
    """Kısa ve emir biçiminde mi. Uyandırma sözcüğü olmadan yalnız bunlar kabul edilir:
    hoparlördeki dizinin sesi de mikrofona gelir."""
    folded = _fold(text)
    if len(re.findall(r"\w+", folded)) > MAX_COMMAND_WORDS:
        return False
    bare = folded.strip(_EDGES)
    return bool(
        _OFF.fullmatch(bare) or _STOP.fullmatch(bare)
        or _NEGATED.search(folded) or _COMMAND.search(folded)
    )


def read_command(text: str, active: bool) -> tuple[Kind, str] | None:
    """(tür, yapılacak iş); kipi ilgilendirmeyen söz None döner ve metin modeline gider."""
    folded = _fold(text)
    found = _ON.match(folded) if len(folded) == len(text) else None
    if found is not None:
        return "on", text[found.end():].strip()
    if not active:
        return None
    bare = folded.strip(_EDGES)
    if _OFF.fullmatch(bare):
        return "off", ""
    if _STOP.fullmatch(bare) or _NEGATED.search(folded):
        return "stop", ""
    if _QUESTION.search(folded) and not _COMMAND.search(folded):
        return None
    return ("act", text.strip()) if bare else None


class Steering:
    """Kipin durumu ve komut turu. Yalnız işçi döngüsünde kullanılır (kilitsiz)."""

    def __init__(
        self, loop: AgentLoop, on_change: Callable[[bool], object], *, idle: float = IDLE_SECONDS
    ) -> None:
        self._loop = loop
        self._on_change = on_change
        self._idle = idle
        self._timer: asyncio.TimerHandle | None = None
        self._previous: tuple[str, str] | None = None  # (önceki komut, nasıl bitti)
        self._interrupted = False
        self._unload: asyncio.Future[None] | None = None  # çöp toplayıcı görevi yarıda bırakmasın
        self.active = False

    def set_active(self, on: bool) -> None:
        self._rest()
        if on:
            self._wait_for_next()
        if on == self.active:
            return
        self.active, self._previous = on, None
        self._loop.context.audit.emit("steering", active=on)
        self._on_change(on)

    def _rest(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _wait_for_next(self) -> None:
        self._rest()
        self._timer = asyncio.get_running_loop().call_later(self._idle, self._expire)

    def _expire(self) -> None:
        self.set_active(False)
        self._unload = asyncio.ensure_future(unload_local_models(self._loop.context.settings))

    async def handle(self, text: str, *, history_external: bool) -> RunResult | None:
        """Söz kipi ilgilendiriyorsa turu burada bitirir; değilse None (olağan tur)."""
        command = read_command(text, self.active)
        settings = effective_settings_for_profile(self._loop.context.settings)
        if command is None or not settings.computer_use.enabled:
            return None
        kind, goal = command
        if self._interrupted and _fold(goal).strip(_EDGES) == "durdur":
            kind, goal = "stop", ""  # süren adımı kesti; yeni bir iş istemedi
        self._interrupted = False
        state = TurnState(
            deadline=monotonic() + settings.max_seconds, history_external=history_external
        )
        started, audit = monotonic(), self._loop.context.audit
        audit.emit("turn_start", turn_id=state.turn_id, input=text, channel="steering")
        self.set_active(kind != "off")
        reason, record = "completed", None
        if goal:
            self._rest()  # iş sürerken süre işlemez
            try:
                reason, answer, record = await self._act(goal, state)
            except _OuterTaskCancelled as cancellation:
                self._interrupted = True
                audit.emit(
                    "turn_cancelled", turn_id=state.turn_id,
                    cleanup_pending=cancellation.cleanup_pending,
                )
                raise
            finally:
                if self.active:
                    self._wait_for_next()
        elif kind == "on":
            answer = t("Bilgisayar bende. Ne yapayım?")
        elif kind == "off":
            answer = t("Bilgisayarı bıraktım.")
        else:
            answer = t("Durdum.")
        result = RunResult(
            text=answer, stop_reason=reason, turn_id=state.turn_id, tool_calls=int(bool(goal)),
            elapsed_seconds=monotonic() - started, record=record,
        )
        audit.emit("turn_end", **result.model_dump(mode="json"))
        return result

    async def _act(self, goal: str, state: TurnState) -> tuple[str, str, TurnRecord | None]:
        """Tek `computer_use` çağrısı: (bitiş nedeni, yanıt, geçmiş kaydı)."""
        loop, context = self._loop, self._loop.context
        if loop.cleanup_pending:
            return "cleanup_pending", t("Önceki adım hâlâ duruyor; birazdan yeniden söyle."), None
        previous, self._previous = self._previous, (goal, "yarıda kaldı")
        memory = SessionMemory()
        if previous is not None:
            memory.add(StepRecord(note=f'Önceki komut ({previous[1]}): "{previous[0]}"'))
        context.services["computer_memory"] = {"turn_id": state.turn_id, "memory": memory}
        context.user_text, context.earlier_text = goal, previous[0] if previous else ""
        call = ToolCall(id=state.turn_id, name="computer_use", arguments={"goal": goal[:500]})
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            result: ToolResult = await _wait_for_turn(
                loop.gate.dispatch(call, context, state, loop.approve),
                context.cancelled,
                (state.deadline or 0.0) - monotonic(),
                loop._pending_cleanup,
            )
        except _TurnCancelled:
            return "cancelled", t("Durdum."), None
        except TimeoutError:
            return "timeout", t("Süre doldu; adım yarıda kaldı."), None
        if result.success:
            self._previous = (goal, "bitti")
            answer = t("Tamam.")
        elif result.data.get("reason") == "done":
            answer = t("Yaptım ama ekranda doğrulayamadım.")
        else:
            answer = result.message
        private = loop._result_private(result)
        record = TurnRecord(
            created_at=created_at, turn_id=state.turn_id, user_text=goal,
            steps=(
                Message(role="assistant", content="", tool_calls=[call], private=private),
                ToolExchange(call_id=call.id, result=result, private=private),
            ),
            answer=answer, tainted=state.tainted,
            # Sabit cümle ekran metni taşımaz; bulut sesine kapatılmasın.
            answer_private=private and answer == result.message,
        )
        return "completed", answer, record
