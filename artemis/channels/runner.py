"""Tek kullanıcıdan eşzamanlı gelen turların onay bağlamını karıştırmaz."""

import asyncio
import dataclasses
from time import monotonic
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from artemis.brain.agent_loop import AgentLoop, RunResult
from artemis.brain.conversation import ConversationContext
from artemis.brain.emotion import emotion_tags_active, strip_emotion_tags
from artemis.brain.models import ToolCall
from artemis.brain.ollama_options import unload_local_models
from artemis.brain.streaming import ResponseStream
from artemis.i18n import t
from artemis.safety.gate import TurnState
from artemis.tools.base import ToolResult

if TYPE_CHECKING:
    from artemis.channels.steering import Steering


class CommandRunner:
    def __init__(self, loop: AgentLoop, context: ConversationContext | None = None) -> None:
        self.loop = loop
        # Geçmişin tek sahibi runner'dır: CLI, panel ve ses aynı geçmişi görür.
        if context is None:
            settings = loop.context.settings
            context = ConversationContext(settings.context_turns, settings.context_token_budget)
        self.conversation = context
        self._lock = asyncio.Lock()
        # Bilgisayar kipi; yalnız masaüstü köprüsü kurar (CLI, Telegram ve rutinlerde None).
        self.steering: Steering | None = None
        self._active_task: asyncio.Task[Any] | None = None
        self.stops = 0  # durdurma sayısı: sıraya alınmış sesli komut da başlamasın (Esc, Durdur)

    def cancel_current(self) -> bool:
        """Yalnız şu anda yürüyen turu iptal eder; sıradaki turu etkilemez."""
        self.stops += 1
        task = self._active_task
        if task is None or task.done():
            return False
        self.loop.context.cancelled.set()
        return True

    def reset_context(self) -> bool:
        """Aktif tur sürerken sıfırlamaz: turun kaydı sıfırlamadan sonra geri yazılırdı."""
        if self._lock.locked():
            return False
        removed = self.conversation.reset()
        self.loop.context.audit.emit("context_reset", removed_turns=removed)
        return True

    async def _run_locked(
        self, text: str, unattended: bool, stream: ResponseStream | None = None,
        attachment: ToolResult | None = None,
        audio_wav: bytes | None = None,
        image_png: bytes | None = None,
        tainted: bool = False,
    ) -> RunResult:
        hide = self.loop.context.settings.memory.hide_history_from_model
        window = None if hide else self.conversation.render()
        # Dış içerikten gelen ya da gözetimsiz metin ekranı yönlendiremez.
        if self.steering is not None and not (unattended or tainted or attachment):
            steered = await self.steering.handle(
                text, history_external=window is not None and window.external
            )
            if steered is not None:
                if steered.record is not None:
                    self.conversation.record(steered.record)
                return steered
        kwargs: dict[str, Any] = {}
        if stream is not None:
            kwargs["stream"] = stream
        if attachment is not None:
            kwargs["attachment"] = attachment
        if audio_wav is not None:
            kwargs["audio_wav"] = audio_wav
        if image_png is not None:
            kwargs["image_png"] = image_png
        if tainted:
            kwargs["tainted"] = True
        result = await self.loop.run(text, window, unattended=unattended, **kwargs)
        tags = emotion_tags_active(self.loop.context.settings.voice)
        if tags:
            stripped_text = strip_emotion_tags(result.text, tags)
            record = result.record
            if record is not None:
                stripped_answer = strip_emotion_tags(record.answer, tags)
                if isinstance(record, BaseModel):
                    record = record.model_copy(update={"answer": stripped_answer})
                elif dataclasses.is_dataclass(record) and not isinstance(record, type):
                    record = dataclasses.replace(record, answer=stripped_answer)
            result = result.model_copy(update={"text": stripped_text, "record": record})
        if result.record is not None:
            self.conversation.record(result.record)
        return result

    async def run(
        self, text: str, *, unattended: bool = False, stream: ResponseStream | None = None,
        attachment: ToolResult | None = None,
        audio_wav: bytes | None = None,
        image_png: bytes | None = None,
        tainted: bool = False,
    ) -> RunResult:
        async with self._lock:
            if not self.loop.cleanup_pending:
                self.loop.context.cancelled.clear()
            if self.steering is not None:
                self.steering.pause()
            task = asyncio.current_task()
            if task is None:
                return await self._run_locked(
                    text,
                    unattended,
                    stream,
                    attachment,
                    audio_wav=audio_wav,
                    image_png=image_png,
                    tainted=tainted,
                )
            self._active_task = task
            try:
                return await self._run_locked(
                    text,
                    unattended,
                    stream,
                    attachment,
                    audio_wav=audio_wav,
                    image_png=image_png,
                    tainted=tainted,
                )
            finally:
                if self._active_task is task:
                    self._active_task = None
                if self.steering is not None:
                    self.steering.resume()
                if self.steering is None or not self.steering.active:
                    await unload_local_models(self.loop.context.settings)
                if not self.loop.cleanup_pending:
                    self.loop.context.cancelled.clear()

    async def set_steering(self, on: bool) -> None:
        """Kipi arayüzden açar/kapatır; kapanınca yüklü kalan görsel model boşaltılır."""
        if self.steering is None:
            return
        self.steering.set_active(on)
        if not on and self.steering.running:
            self.cancel_current()
        if not on and not self._lock.locked():
            await unload_local_models(self.loop.context.settings)

    async def dispatch_tool(self, name: str, arguments: BaseModel) -> ToolResult:
        """UI'nin tipli çağrısı: LLM olmadan, aynı kilit ve SafetyGate ile yeni tur."""
        if self._lock.locked() or self.loop.cleanup_pending:
            return ToolResult(message=t("Başka bir işlem sürüyor; araç çalıştırılmadı."))
        async with self._lock:
            context = self.loop.context
            context.cancelled.clear()
            self._active_task = asyncio.current_task()
            hide = context.settings.memory.hide_history_from_model
            state = TurnState(
                deadline=monotonic() + context.settings.max_seconds,
                history_external=False if hide else self.conversation.render().external,
            )
            context.audit.emit("turn_start", turn_id=state.turn_id, channel="typed_tool")
            context.control_request = True
            try:
                return await self.loop.gate.dispatch(
                    ToolCall(
                        id=state.turn_id, name=name, arguments=arguments.model_dump(mode="json")
                    ),
                    context,
                    state,
                    self.loop.approve,
                )
            finally:
                context.control_request = False
                self._active_task = None
                if not self.loop.cleanup_pending:
                    context.cancelled.clear()
