"""Ses denetleyicisinin konuşmacı tanıma (ses izi, ADR 0107) adımları (core.py'den ayrıldı).

`LiveStepsMixin` gibi karışım sınıfıdır; karar sırası ve durum denetleyicide kalır. Ses izi
yalnız komut düşürebilir; onay/izin vermez.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from artemis.channels.steering import cancels_running
from artemis.i18n import t

if TYPE_CHECKING:
    from artemis.channels.voice.contracts import AudioSegment, SpeakerVerifierLike

logger = logging.getLogger(__name__)


class SpeakerStepsMixin:
    """`VoiceController`'ın konuşmacı denetimi ve öğrenme adımları."""

    if TYPE_CHECKING:
        _closed: bool
        _stop: asyncio.Event
        _capture_epoch: int
        _output_active: bool
        _spoken_text: str
        _spoken_until: float
        _cut_at: float
        _event: Callable[..., None]
        on_transcript: Callable[[str], None]
        on_state: Callable[[str], None]
        on_timing: Callable[[str, float], None]

    def _init_speaker(self, verifier: SpeakerVerifierLike | None) -> None:
        # ADR 0107: yalnız bilgisayar kipinde başka sesleri düşürür; asla onay/izin vermez.
        self._speaker = verifier
        self._speaker_failing: set[str] = set()
        self._speaker_told: set[str] = set()
        self._speaker_tasks: set[asyncio.Task[None]] = set()

    def _during_output(self, speech_start: float) -> bool:
        """Söz kendi sesimiz sürerken mi başladı; böyle sözden ses izi öğrenilmez."""
        return (
            self._output_active
            or (bool(self._spoken_text) and speech_start <= self._spoken_until)
            or speech_start <= self._cut_at
        )

    async def _rejects_speaker(
        self,
        uid: int,
        segment: AudioSegment,
        epoch: int,
        *,
        overheard: bool,
        command: str | None,
    ) -> bool:
        """Duyulan sözü ses iziyle sınar; True ise söz burada sonlanır."""
        if not (
            overheard
            and command
            and not cancels_running(command)
            and self._speaker is not None
            and self._speaker.ready
        ):
            return False
        matched, similarity = await self._check_speaker(segment.pcm)
        if self._closed or self._stop.is_set() or epoch != self._capture_epoch:
            self._event(uid, "terminal", outcome="cancelled", reason="capture_invalidated")
            return True
        if similarity is not None:
            self.on_timing("speaker_similarity", similarity)
        if matched is False:
            self.on_transcript(t("Başka ses algılandı; komut yok sayıldı."))
            self._event(uid, "terminal", outcome="rejected", reason="other_speaker")
            return True
        return False

    def _speaker_failed(self, step: str, error: Exception) -> None:
        """Sınama ve öğrenme ayrı izlenir: birinin geçici hatası öbürününkini gizlemez."""
        if step not in self._speaker_failing:
            self._speaker_failing.add(step)
            logger.warning("Ses izi işlemi başarısız: %s (%s).", step, type(error).__name__)
        if step not in self._speaker_told:
            self._speaker_told.add(step)
            self.on_state(f"speaker:unavailable:{step}:")

    async def _check_speaker(self, pcm: bytes) -> tuple[bool | None, float | None]:
        if self._speaker is None:
            return None, None
        try:
            result = await asyncio.to_thread(self._speaker.check, pcm)
        except (OSError, RuntimeError, ValueError) as error:
            self._speaker_failed("check", error)
            return None, None
        self._speaker_failing.discard("check")
        return result

    def _learn_speaker(self, pcm: bytes, *, eligible: bool) -> None:
        if self._speaker is not None and eligible:
            self._schedule_speaker_learn(pcm)

    def _schedule_speaker_learn(self, pcm: bytes) -> None:
        """Öğrenme komut gönderildikten sonra arka planda çalışır; gecikme eklemez."""
        task = asyncio.create_task(self._run_speaker_learn(pcm))
        self._speaker_tasks.add(task)
        task.add_done_callback(self._speaker_tasks.discard)

    async def _run_speaker_learn(self, pcm: bytes) -> None:
        if self._speaker is None or self._closed:
            return
        try:
            await asyncio.to_thread(self._speaker.learn, pcm)
        except (OSError, RuntimeError, ValueError) as error:
            self._speaker_failed("learn", error)
        else:
            self._speaker_failing.discard("learn")

    async def _settle_speaker(self) -> None:
        tasks = list(self._speaker_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _close_speaker(self) -> None:
        await self._settle_speaker()
        if self._speaker is not None:
            self._speaker.close()
            self._speaker = None

    def reset_speaker_print(self) -> None:
        """Kayıtlı ses izini çalışma anında sıfırlar."""
        if self._speaker is not None:
            self._speaker.reset()
