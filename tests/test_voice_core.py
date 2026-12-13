"""Ses kanalı sözleşmeleri sahte adaptörlerle sınanır."""

import asyncio
import math
from time import monotonic
from types import SimpleNamespace

import pytest

from artemis.brain.agent_loop import RunResult
from artemis.channels.voice.core import (
    AudioFrame,
    AudioSegment,
    PCMChunk,
    VoiceController,
    find_wake_word,
)
from artemis.config.settings import VoiceConfig
from bench.voice_latency import group_live_events


class FakeMic:
    def __init__(self, frames=(), delay=0):
        self.items = list(frames)
        self.delay = delay
        self.discarded = 0
        self.closed = False

    async def frames(self):
        for frame in self.items:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield frame

    def discard_pending(self):
        self.discarded += 1

    def pause(self):
        pass

    def resume(self):
        pass

    async def close(self):
        self.closed = True


class FakeVAD:
    def __init__(self, voiced):
        self.voiced = iter(voiced)

    def is_speech(self, _pcm):
        return next(self.voiced, False)


class FakeRecognizer:
    def __init__(self, texts):
        self.texts = iter(texts)
        self.calls = 0
        self.partial_calls = 0

    async def transcribe(self, _pcm):
        self.calls += 1
        return next(self.texts, "")

    async def transcribe_partial(self, _pcm):
        self.partial_calls += 1
        return "artemis delete_file path"


class FakeRunner:
    def __init__(self):
        self.commands = []
        self.cancelled = 0

    def cancel_current(self):
        self.cancelled += 1
        return True

    async def run(self, text):
        self.commands.append(text)
        return RunResult(text="yanıt", stop_reason="completed", turn_id="t")


class FakeTTS:
    def __init__(self):
        self.closed = False

    async def stream(self, _text, _cancelled):
        yield PCMChunk(b"\x01\x00")

    async def close(self):
        self.closed = True


class FakeSink:
    def __init__(self):
        self.chunks = []
        self.closed = False

    async def play(self, chunks, cancelled, on_first_pcm):
        async for chunk in chunks:
            if cancelled.is_set():
                return
            self.chunks.append(chunk.pcm)
            on_first_pcm()

    async def close(self):
        self.closed = True


async def test_standalone_wake_acknowledges_without_model_and_opens_followup():
    runner = FakeRunner()
    sink = FakeSink()
    states = []
    heard = []
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer(["Artemis"]),
        FakeTTS(), sink, on_state=states.append, on_transcript=heard.append,
    )
    try:
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 0, 1))
        await controller._settle_active()
        assert runner.commands == []
        assert sink.chunks
        assert heard == ["Artemis"]
        assert states[-1] == "awaiting_command"
        assert controller._wake_command("saat kaç") == "saat kaç"
    finally:
        await controller.close()


async def test_input_level_and_heard_text_do_not_dispatch_non_wake_speech():
    runner = FakeRunner()
    levels = []
    heard = []
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic([AudioFrame(b"\xff\x7f", monotonic())]),
        FakeVAD([False]), FakeRecognizer(["selam"]), FakeTTS(), FakeSink(),
        on_input_level=levels.append, on_transcript=heard.append,
    )
    await controller._handle_utterance(AudioSegment(b"\x00\x00", 0, 1))
    await controller.run()
    assert heard == ["selam"]
    assert levels == [100]
    assert runner.commands == []


def test_wake_word_uses_word_boundaries_and_casefold():
    controller = object.__new__(VoiceController)
    controller.config = VoiceConfig(wake_word="artemis", followup_seconds=8)
    controller.clock = lambda: 10.0
    controller._followup_until = 0.0
    controller.continuous = False

    assert controller._wake_command("ARTEMİS, saat kaç?") == "saat kaç?"
    assert controller._wake_command("heyartemis saat kaç") is None
    assert controller._wake_command("Artemis'i aç") == "aç"  # K12 S2: Türkçe ek karışmaz
    assert controller._wake_command("Artemis’e söyle") == "söyle"
    assert controller._wake_command("Artemis'i") == ""
    assert controller._wake_command("artemis") == ""
    assert controller._wake_command("saat kaç") == "saat kaç"
    assert controller._wake_command("Artemis?") == ""
    assert controller._wake_command("Artemis? saat kaç?") == "saat kaç?"
    assert controller._wake_command("saat kaç") is None


@pytest.mark.parametrize("transcript", [
    "Artemis. Abone olmayı unutmayın.",
    "Artemis, bu videoyu izlediğiniz için teşekkür ederim",
    "Artemis Altyazı M.K.",
])
def test_ghost_tail_after_wake_is_wake_only(transcript: str):
    # Canlı 2026-10-26: Whisper kısa "Artemis"e altyazı kalıbı ekledi, kuyruk komut sanıldı.
    controller = object.__new__(VoiceController)
    controller.config = VoiceConfig(wake_word="artemis", followup_seconds=8)
    controller.clock = lambda: 10.0
    controller._followup_until = 0.0
    controller.continuous = False

    assert controller._wake_command(transcript) == ""
    assert controller._followup_until == 18.0


@pytest.mark.parametrize(
    ("transcript", "command"),
    [
        # Uçtan uca denemede Whisper'ın gerçekten yazdığı biçimler.
        ("Artemiz tarayıcıyı aç", "tarayıcıyı aç"),
        ("Arteniz, ses seviyesini kıs.", "ses seviyesini kıs."),
        ("Ar temiz bilgisayarı kapat", "bilgisayarı kapat"),
        ("Arkemiz müziği durdur", "müziği durdur"),
        ("artemiş saat kaç", "saat kaç"),
        ("Artemıs", ""),
    ],
)
def test_wake_word_accepts_close_spellings(transcript: str, command: str):
    controller = object.__new__(VoiceController)
    controller.config = VoiceConfig(wake_word="artemis", followup_seconds=8)
    controller.clock = lambda: 10.0
    controller._followup_until = 0.0
    controller.continuous = False

    assert controller._wake_command(transcript) == command


@pytest.mark.parametrize(
    "transcript",
    [
        "sesi artırmış", "hatemiz son", "Artemisia çiçeği", "temiz bir oda", "Ar, temiz",
        "ertesi gün",
        # Harf düşmesi: sentetik ölçümde gündelik cümle uyandırıyordu (ADR 0045).
        "Benzin fiyatları yine artmış.", "artmis", "artemisi",
    ],
)
def test_wake_word_rejects_other_words(transcript: str):
    assert find_wake_word(transcript, "artemis") is None


def test_short_wake_word_needs_exact_match():
    assert find_wake_word("artemis aç", "artemis") == (0, 7)
    assert find_wake_word("artemiz aç", "artemis") == (0, 7)
    assert find_wake_word("ev aç", "eva") is None
    assert find_wake_word("eva aç", "eva") == (0, 3)


def test_expired_followup_does_not_dispatch():
    controller = object.__new__(VoiceController)
    controller.config = VoiceConfig(followup_seconds=2)
    controller.clock = lambda: 20.0
    controller._followup_until = 19.0
    controller.continuous = False

    assert controller._wake_command("saat kaç") is None


async def test_only_final_vad_segment_dispatches_and_resources_close():
    # İki konuşma çerçevesi ve bitiş sessizliği tek nihai STT çağrısı üretir.
    frames = [AudioFrame(b"a", float(i)) for i in range(7)]
    mic = FakeMic(frames)
    runner = FakeRunner()
    recognizer = FakeRecognizer(["artemis saat kaç?"])
    sink = FakeSink()
    tts = FakeTTS()
    controller = VoiceController(
        runner,
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        mic,
        FakeVAD([True, True, False, False, False, False, False]),
        recognizer,
        tts,
        sink,
    )

    await controller.run()
    await asyncio.sleep(0)

    assert recognizer.calls == 1
    assert runner.commands == ["saat kaç?"]
    assert sink.chunks == [b"\x01\x00"]
    assert mic.closed and sink.closed and tts.closed


async def test_timeline_keeps_capture_speech_end_and_real_sink_marker():
    now = [20.0]
    events = []
    frames = [AudioFrame(b"a", float(i)) for i in range(7)]
    recognizer = FakeRecognizer(["artemis saat kaç?"])
    original_transcribe = recognizer.transcribe

    async def slow_transcribe(pcm):
        now[0] += 0.8
        return await original_transcribe(pcm)

    recognizer.transcribe = slow_transcribe
    runner = FakeRunner()
    sink = FakeSink()
    controller = VoiceController(
        runner,
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        FakeMic(frames),
        FakeVAD([True, True, False, False, False, False, False]),
        recognizer,
        FakeTTS(),
        sink,
        clock=lambda: now[0],
        on_timing=lambda stage, timestamp: events.append((stage, timestamp)),
    )
    original_play = sink.play

    async def clocked_play(chunks, cancelled, on_first_pcm):
        now[0] += 0.4
        await original_play(chunks, cancelled, on_first_pcm)

    sink.play = clocked_play
    await controller.run()

    stamps = dict(events)
    assert stamps["speech_end"] == 1.0  # Son konuşma karesi, son sessizlikten önce.
    assert stamps["stt_final"] >= 1.8
    assert stamps["model_complete"] >= stamps["stt_final"]
    assert stamps["first_pcm"] >= stamps["model_complete"] + 0.4


async def test_partial_transcript_never_dispatches():
    frames = [AudioFrame(b"a", monotonic() + index * 0.02) for index in range(65)]
    recognizer = FakeRecognizer(["delete_file önemli.txt"])
    runner = FakeRunner()
    controller = VoiceController(
        runner,
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        FakeMic(frames),
        FakeVAD([True] * 60 + [False] * 5),
        recognizer,
        FakeTTS(),
        FakeSink(),
    )

    await controller.run()

    assert recognizer.partial_calls >= 1
    assert runner.commands == []


async def test_reply_end_does_not_open_followup_by_default():
    class StreamRunner(FakeRunner):
        async def run(self, text, stream=None):
            return await super().run(text)

    for streaming in (False, True):
        controller = VoiceController(
            StreamRunner(), VoiceConfig(followup_seconds=5), FakeMic(), FakeVAD([]),
            FakeRecognizer([]), FakeTTS(), FakeSink(), clock=lambda: 100.0,
            stream_responses=streaming,
        )
        await controller._run_and_speak("saat kaç")
        assert controller._followup_until == 0.0
        assert controller._wake_command("hava nasıl") is None


async def test_ack_is_synthesized_once_and_replayed():
    calls = []

    class CountingTTS(FakeTTS):
        async def stream(self, text, cancelled):
            calls.append(text)
            async for chunk in super().stream(text, cancelled):
                yield chunk

    sink = FakeSink()
    controller = VoiceController(
        FakeRunner(), VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer([]),
        CountingTTS(), sink,
    )
    await controller._acknowledge_wake()
    await controller._acknowledge_wake()
    assert calls == ["Seni dinliyorum."]
    assert len(sink.chunks) == 2 and sink.chunks[0] == sink.chunks[1] != b""


async def test_successful_reply_renews_followup_window():
    now = [100.0]
    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(followup_seconds=5, followup_listening=True),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        FakeTTS(),
        FakeSink(),
        clock=lambda: now[0],
    )
    await controller._run_and_speak("saat kaç")
    assert controller._followup_until == 105.0
    assert controller._wake_command("hava nasıl") == "hava nasıl"


async def test_assistant_echo_does_not_start_turn_or_consume_followup():
    runner = FakeRunner()
    controller = VoiceController(
        runner, VoiceConfig(require_wake_during_output=False), FakeMic(), FakeVAD([]),
        FakeRecognizer(["Tarayıcıyı kapat.", "Tarayıcıyı aç."]),
        FakeTTS(), FakeSink(), clock=lambda: 12.0,
    )
    controller._spoken_text = "Tarayıcıyı kapattım. Başka bir şey ister misin?"
    controller._spoken_until = 11.2
    controller._followup_until = 30.0
    try:
        # STT geç bitse bile yakalama zamanı yankı penceresi içindedir.
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10, 11))
        assert runner.commands == []
        assert controller._followup_until == 30
        # Farklı yeni komut aynı zaman penceresinde alınır.
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10.5, 11))
        await controller._settle_active()
        assert runner.commands == ["Tarayıcıyı aç."]
    finally:
        await controller.close()


async def test_unknown_echo_cannot_use_followup_but_new_wake_command_can():
    runner = FakeRunner()
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]),
        FakeRecognizer(["Tereyiciyi kapat", "Artemis tarayıcı aç"]),
        FakeTTS(), FakeSink(), clock=lambda: 12.0,
    )
    controller._spoken_text = "Tarayıcıyla ilgili işlem tamamlandı."
    controller._spoken_until = 11.2
    controller._output_requires_wake = True
    controller._followup_until = 30.0
    try:
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10, 11))
        assert runner.commands == []
        assert controller._followup_until == 30
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10.5, 11))
        await controller._settle_active()
        assert runner.commands == ["tarayıcı aç"]
    finally:
        await controller.close()


async def test_wake_ack_does_not_require_repeating_wake_for_followup():
    runner = FakeRunner()
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]),
        FakeRecognizer(["Artemis", "tarayıcı aç"]),
        FakeTTS(), FakeSink(), clock=lambda: 12.0,
    )
    try:
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10, 11))
        await controller._settle_active()
        assert controller._spoken_text == "Seni dinliyorum."
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 12.1, 13))
        await controller._settle_active()
        assert runner.commands == ["tarayıcı aç"]
    finally:
        await controller.close()


def test_same_human_words_after_echo_window_are_allowed():
    controller = VoiceController(
        FakeRunner(), VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer([]),
        FakeTTS(), FakeSink(),
    )
    controller._spoken_text = "Tarayıcı açmak için istek gönderdim."
    controller._spoken_until = 10
    assert controller._is_spoken_echo("Tarayıcı aç", 9)
    assert not controller._is_spoken_echo("Tarayıcı aç", 11)


class BlockingRunner(FakeRunner):
    async def run(self, text):
        self.commands.append(text)
        await asyncio.Future()


async def test_stream_eof_cancels_pending_provider_after_non_wake_noise():
    start = monotonic()
    frames = [
        *[AudioFrame(b"a", start + index * 0.02) for index in range(7)],
        *[AudioFrame(b"b", start + 1 + index * 0.02) for index in range(7)],
    ]
    recognizer = FakeRecognizer(["artemis do it", "noise"])
    runner = BlockingRunner()
    controller = VoiceController(
        runner,
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        FakeMic(frames, delay=0.01),
        FakeVAD([True, True, *([False] * 5), True, True, *([False] * 5)]),
        recognizer,
        FakeTTS(),
        FakeSink(),
    )

    await controller.run()

    assert runner.commands == ["do it"]
    assert runner.cancelled == 1
    assert recognizer.calls == 2


class BlockingSink(FakeSink):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.aborted = False

    async def play(self, _chunks, _cancelled, on_first_pcm):
        on_first_pcm()
        self.started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.aborted = True
            raise


async def test_noise_does_not_interrupt_but_final_wake_command_does():
    runner = BlockingRunner()
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]),
        FakeRecognizer(["", "background noise", "Artemis open Brave"]),
        FakeTTS(), FakeSink(),
    )
    controller._active = asyncio.create_task(controller._run_and_speak("first command"))
    await asyncio.sleep(0)
    original = controller._active
    try:
        for _ in range(2):
            await controller._handle_utterance(AudioSegment(b"\x00\x00", 0, 1))
            assert controller._active is original
            assert not original.done()
            assert runner.cancelled == 0
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 0, 1))
        await asyncio.sleep(0)
        assert original.cancelled()
        assert runner.cancelled == 1
        assert runner.commands == ["first command", "open Brave"]
    finally:
        await controller.close()


@pytest.mark.parametrize(
    ("transcript", "config", "followup", "command"),
    [
        ("", {}, False, None),
        ("background noise", {}, True, None),
        ("background noise", {"continuous_mode": True}, False, None),
        ("yanıt", {"continuous_mode": True, "require_wake_during_output": False}, False, None),
        ("Artemis dur", {}, False, "dur"),
        ("Artemis saat kaç", {"continuous_mode": True}, False, "saat kaç"),
        ("dur", {"continuous_mode": True, "require_wake_during_output": False}, False, "dur"),
        ("dur", {"require_wake_during_output": False}, True, "dur"),
    ],
)
async def test_run_interrupts_playback_only_after_accepted_final_transcript(
    transcript, config, followup, command,
):
    runner = FakeRunner()
    sink = BlockingSink()
    final_started = asyncio.Event()
    allow_final = asyncio.Event()
    processed = asyncio.Event()

    class Recognizer(FakeRecognizer):
        async def transcribe(self, pcm):
            final_started.set()
            await allow_final.wait()
            return await super().transcribe(pcm)

    class Mic(FakeMic):
        async def frames(self):
            await sink.started.wait()
            # Eski 180 ms sınırından uzun gürültü ve sahte Artemis kısmi sonucu
            # oynatmayı kesmemeli; yalnız kabul edilen nihai söz kesebilir.
            for _ in range(60):
                yield AudioFrame(b"\x01\x00", monotonic())
            for _ in range(5):
                yield AudioFrame(b"\x00\x00", monotonic())
            processed.set()
            # EOF ayrı kapatma nedeni; bu denetimler açık mikrofonla yapılır.
            await asyncio.Future()

    recognizer = Recognizer([transcript])
    controller = VoiceController(
        runner,
        # ADR 0040 kuralları; uyandırmasız susturma (ADR 0042) ayrı testlerde sınanır.
        VoiceConfig(pre_roll_ms=0, end_silence_ms=100, barge_in_without_wake=False, **config),
        Mic(),
        FakeVAD([True] * 60 + [False] * 5), recognizer, FakeTTS(), sink,
    )
    if followup:
        controller._followup_until = monotonic() + 60
    followup_until = controller._followup_until
    controller._active = asyncio.create_task(controller._run_and_speak("first"))
    original = controller._active
    listening = asyncio.create_task(controller.run())
    try:
        await asyncio.wait_for(final_started.wait(), 1)
        assert recognizer.partial_calls >= 1
        assert not sink.aborted
        assert runner.cancelled == 0
        assert runner.commands == ["first"]
        assert controller._followup_until == followup_until
        allow_final.set()
        await asyncio.wait_for(processed.wait(), 1)
        await asyncio.wait_for(controller._segments.join(), 1)
        await asyncio.sleep(0)
        if command is None:
            assert not sink.aborted
            assert runner.cancelled == 0
            assert controller._active is original and not original.done()
            assert runner.commands == ["first"]
            assert controller._followup_until == followup_until
        else:
            assert sink.aborted
            assert original.cancelled()
            assert runner.cancelled == 1
            assert runner.commands == ["first", command]
    finally:
        allow_final.set()
        controller.request_stop()
        await asyncio.wait_for(listening, 1)
    assert original.done()
    assert controller.microphone.closed and sink.closed and controller.synthesizer.closed


async def test_run_accepts_followup_during_dinliyorum_without_repeating_wake():
    runner = FakeRunner()
    sink = BlockingSink()
    processed = asyncio.Event()
    acknowledgements = []

    class Mic(FakeMic):
        async def frames(self):
            for _ in range(2 + 5):
                yield AudioFrame(b"\x01\x00", monotonic())
            await sink.started.wait()
            acknowledgements.append(controller._active)
            assert controller._spoken_text == "Seni dinliyorum."
            for _ in range(60 + 5):
                yield AudioFrame(b"\x01\x00", monotonic())
            processed.set()
            await asyncio.Future()

    controller = VoiceController(
        runner, VoiceConfig(pre_roll_ms=0, end_silence_ms=100), Mic(),
        FakeVAD([True] * 2 + [False] * 5 + [True] * 60 + [False] * 5),
        FakeRecognizer(["Artemis", "Seni dinliyorum, saat kaç"]), FakeTTS(), sink,
    )
    listening = asyncio.create_task(controller.run())
    try:
        await asyncio.wait_for(processed.wait(), 1)
        await asyncio.wait_for(controller._segments.join(), 1)
        await asyncio.sleep(0)
        assert acknowledgements[0].cancelled()
        assert sink.aborted
        assert runner.commands == ["saat kaç"]
    finally:
        controller.request_stop()
        await asyncio.wait_for(listening, 1)


async def test_stream_eof_aborts_pending_playback_after_non_wake_noise():
    start = monotonic()
    frames = [
        *[AudioFrame(b"a", start + index * 0.02) for index in range(7)],
        *[AudioFrame(b"b", start + 1 + index * 0.02) for index in range(15)],
    ]
    recognizer = FakeRecognizer(["artemis do it", "noise"])
    runner = FakeRunner()
    sink = BlockingSink()

    class Mic(FakeMic):
        async def frames(self):
            async for frame in super().frames():
                yield frame
            # Gürültü reddedildi; oynatma yalnız bundan sonraki EOF ile kapanır.
            assert sink.started.is_set() and not sink.aborted
            assert runner.cancelled == 0

    controller = VoiceController(
        runner,
        # ADR 0040 yolu: uyandırmasız söz kesme (ADR 0042) kapalıyken gürültü susturmaz.
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100, barge_in_without_wake=False),
        Mic(frames, delay=0.01),
        FakeVAD([True, True, *([False] * 5), *([True] * 10), *([False] * 5)]),
        recognizer,
        FakeTTS(),
        sink,
    )

    await controller.run()

    assert sink.aborted
    assert runner.cancelled == 1
    assert runner.commands == ["do it"]


async def test_capped_utterance_is_dropped_then_next_wake_command_runs():
    states = [True] * 7 + [False] * 3 + [True, True, False, False, False]
    frames = [
        AudioFrame(bytes([index]), monotonic() + index * 0.02) for index in range(len(states))
    ]
    recognizer = FakeRecognizer(["artemis sonraki komut"])
    runner = FakeRunner()
    controller = VoiceController(
        runner,
        VoiceConfig(
            frame_ms=30,
            pre_roll_ms=0,
            end_silence_ms=100,
            max_utterance_seconds=0.15,
        ),
        FakeMic(frames),
        FakeVAD(states),
        recognizer,
        FakeTTS(),
        FakeSink(),
    )

    await controller.run()

    assert recognizer.calls == 1
    assert runner.commands == ["sonraki komut"]
    assert b"\x00" not in repr(AudioSegment(b"\x00private", 1.0, 2.0)).encode()


def test_live_benchmark_counts_invalid_backward_and_missing_audio_sessions():
    stages = ["speech_start", "speech_end", "stt_final", "model_complete", "first_pcm"]
    valid = [{"stage": stage, "timestamp": float(index)} for index, stage in enumerate(stages)]
    backward = [
        {"stage": stage, "timestamp": stamp}
        for stage, stamp in zip(stages, [10.0, 11.0, 12.0, 9.0, 13.0], strict=True)
    ]
    missing_pcm = [
        {"stage": stage, "timestamp": float(index)} for index, stage in enumerate(stages[:-1])
    ]
    aborted = [
        {"stage": "speech_start", "timestamp": 20.0},
        {"stage": "speech_end", "timestamp": 21.0},
    ]

    completed, aborted_count, no_audio, invalid = group_live_events(
        valid + backward + missing_pcm + aborted
    )

    assert len(completed) == 1
    assert (aborted_count, no_audio, invalid) == (1, 1, 1)


async def test_on_state_reports_one_command_as_listening_thinking_speaking_off():
    # Durum sırası ekran için sözleşmedir: komut bitince dinlemeye dönülür, kapanışta "off".
    states: list[str] = []
    frames = [AudioFrame(b"a", float(i)) for i in range(7)]
    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        FakeMic(frames),
        FakeVAD([True, True, False, False, False, False, False]),
        FakeRecognizer(["artemis saat kaç?"]),
        FakeTTS(),
        FakeSink(),
        on_state=states.append,
    )

    await controller.run()

    assert states == ["listening", "thinking", "speaking", "listening", "off"]


async def test_run_command_kwarg_replaces_runner_and_default_is_runner_run():
    runner = FakeRunner()
    seen: list[str] = []

    async def run_command(text):
        seen.append(text)
        return RunResult(text="", stop_reason="completed", turn_id="t")

    frames = [AudioFrame(b"a", float(i)) for i in range(7)]
    controller = VoiceController(
        runner,
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        FakeMic(frames),
        FakeVAD([True, True, False, False, False, False, False]),
        FakeRecognizer(["artemis saat kaç?"]),
        FakeTTS(),
        FakeSink(),
        run_command=run_command,
    )

    await controller.run()

    assert seen == ["saat kaç?"]
    assert runner.commands == []
    default = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer([]), FakeTTS(), FakeSink()
    )
    assert default.run_command == runner.run


def _continuous(texts, *, continuous=True, **config):
    runner = FakeRunner()
    sink = FakeSink()
    states = []
    controller = VoiceController(
        runner, VoiceConfig(continuous_mode=continuous, **config), FakeMic(), FakeVAD([]),
        FakeRecognizer(texts), FakeTTS(), sink, clock=lambda: 100.0, on_state=states.append,
    )
    return controller, runner, sink, states


async def _say(controller, start=50.0):
    await controller._handle_utterance(AudioSegment(b"\x00\x00", start, start + 1))
    await controller._settle_active()


async def test_continuous_mode_runs_commands_without_wake_word_and_default_does_not():
    on, runner_on, _, _ = _continuous(["saat kaç", "Artemis hava nasıl"])
    off, runner_off, _, _ = _continuous(["saat kaç"], continuous=False)
    try:
        await _say(on)
        await _say(on)
        await _say(off)
        assert runner_on.commands == ["saat kaç", "hava nasıl"]
        assert runner_off.commands == []
    finally:
        await on.close()
        await off.close()


async def test_continuous_wake_alone_still_acknowledges():
    controller, runner, sink, _ = _continuous(["Artemis"])
    try:
        await _say(controller)
        assert runner.commands == []
        assert controller._spoken_text == "Seni dinliyorum."
        assert sink.chunks
    finally:
        await controller.close()


@pytest.mark.parametrize("phrase", [
    "Artemis, kesintisiz moda geç",
    "Artemis, Kesintisiz modu aç",
    "Artemis, kesintisiz mod aç",
    "Artemis, SÜREKLİ DİNLE",
    "artemis sürekli dinle",
    "Artemis, kesintisiz sohbete geç.",
    "Artemis, kesintisiz sohbet modunu başlat",
    "Artemis, Gezintisiz sohbet moduna geç bakayım.",
])
async def test_voice_toggle_enables_locally_with_spoken_confirmation(phrase):
    controller, runner, _, states = _continuous([phrase], continuous=False)
    try:
        await _say(controller)
        assert runner.commands == []
        assert controller.continuous is True
        assert controller._spoken_text == "Kesintisiz mod açık."
        assert "mode:on" in states
    finally:
        await controller.close()


@pytest.mark.parametrize("phrase", [
    "kesintisiz modu kapat", "Kesintisiz moddan çık", "Artemis normal moda geç",
    "kesintisiz sohbeti bitir",
])
async def test_voice_toggle_disables_locally_with_spoken_confirmation(phrase):
    controller, runner, _, states = _continuous([phrase])
    try:
        await _say(controller)
        assert runner.commands == []
        assert controller.continuous is False
        assert controller._spoken_text == "Kesintisiz mod kapalı."
        assert "mode:off" in states
    finally:
        await controller.close()


async def test_voice_toggle_on_requires_wake_or_open_followup():
    bare, runner_bare, _, states_bare = _continuous(["kesintisiz moda geç"], continuous=False)
    awaiting, runner_awaiting, _, _ = _continuous(["kesintisiz moda geç"], continuous=False)
    window, runner_window, _, _ = _continuous(["kesintisiz moda geç"], continuous=False)
    off, runner_off, _, states_off = _continuous(["kesintisiz modu kapat"], continuous=True)
    try:
        await _say(bare)
        assert bare.continuous is False
        assert bare._spoken_text == ""
        assert runner_bare.commands == []
        assert "mode:on" not in states_bare

        awaiting._awaiting_followup = True
        await _say(awaiting)
        assert awaiting.continuous is True
        assert awaiting._spoken_text == "Kesintisiz mod açık."
        assert runner_awaiting.commands == []

        window._followup_until = 105.0
        await _say(window)
        assert window.continuous is True
        assert window._spoken_text == "Kesintisiz mod açık."
        assert runner_window.commands == []

        await _say(off)
        assert off.continuous is False
        assert off._spoken_text == "Kesintisiz mod kapalı."
        assert runner_off.commands == []
        assert "mode:off" in states_off
    finally:
        await bare.close()
        await awaiting.close()
        await window.close()
        await off.close()


async def test_wake_command_clears_awaiting_followup_so_run_does_not_emit_listening_while_busy():
    now = [10.0]
    states: list[str] = []
    thinking_started = asyncio.Event()
    allow_reply = asyncio.Event()
    checked = asyncio.Event()

    class SlowRunner(FakeRunner):
        async def run(self, text):
            thinking_started.set()
            await allow_reply.wait()
            return await super().run(text)

    class SlowRecognizer(FakeRecognizer):
        async def transcribe(self, pcm):
            # STT sürerken takip penceresi kapanmış olsun.
            now[0] = 11.0
            return await super().transcribe(pcm)

    class Mic(FakeMic):
        async def frames(self):
            for _ in range(7):
                yield AudioFrame(b"\x00\x00", now[0])
            await thinking_started.wait()
            yield AudioFrame(b"\x00\x00", now[0])
            yield AudioFrame(b"\x00\x00", now[0])
            checked.set()
            await asyncio.Future()

    controller = VoiceController(
        SlowRunner(),
        VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        Mic(),
        FakeVAD([True, True, False, False, False, False, False]),
        SlowRecognizer(["Artemis saat kaç"]),
        FakeTTS(),
        FakeSink(),
        clock=lambda: now[0],
        on_state=states.append,
    )
    controller._awaiting_followup = True
    controller._followup_until = 10.5
    listening = asyncio.create_task(controller.run())
    try:
        await asyncio.wait_for(checked.wait(), 1)
        assert states == ["listening", "thinking"]
        assert not controller._awaiting_followup
    finally:
        allow_reply.set()
        controller.request_stop()
        await asyncio.wait_for(listening, 1)


async def test_toggle_phrase_inside_longer_sentence_is_a_normal_command():
    controller, runner, _, _ = _continuous(
        ["kesintisiz moda geç ve saati söyle"], continuous=False
    )
    try:
        await _say(controller)
        assert controller.continuous is False
        assert runner.commands == []
        controller.continuous = True
        controller.recognizer = FakeRecognizer(["Artemis kesintisiz moda geçmeyi anlat"])
        await _say(controller)
        assert controller.continuous is True
        assert runner.commands == ["kesintisiz moda geçmeyi anlat"]
    finally:
        await controller.close()


async def test_continuous_still_needs_wake_while_assistant_is_speaking():
    controller, runner, _, _ = _continuous(["tarayıcıyı aç", "Artemis tarayıcıyı aç"])
    controller._spoken_text = "Hava bugün güneşli olacak."
    controller._spoken_until = math.inf
    controller._output_requires_wake = True
    try:
        await _say(controller, start=60.0)
        assert runner.commands == []
        await _say(controller, start=61.0)
        assert runner.commands == ["tarayıcıyı aç"]
    finally:
        await controller.close()


async def test_continuous_still_ignores_assistant_echo():
    controller, runner, _, _ = _continuous(["Hava bugün güneşli olacak."])
    controller._spoken_text = "Hava bugün güneşli olacak."
    controller._spoken_until = 101.0
    try:
        await _say(controller, start=99.0)
        assert runner.commands == []
    finally:
        await controller.close()


def test_segmenter_detects_on_denoised_but_keeps_raw_audio_for_stt():
    from artemis.channels.voice.core import AudioSegmenter
    from artemis.config.settings import VoiceConfig

    config = VoiceConfig()
    voiced = [False] * 3 + [True] * 4 + [False] * (config.end_silence_ms // config.frame_ms)
    segmenter = AudioSegmenter(config, FakeVAD(voiced))
    segment = None
    for index in range(len(voiced)):
        denoised, raw = bytes([index]) * 4, bytes([100 + index]) * 4
        segment = segmenter.push(denoised, float(index), raw) or segment
        if index == 4:
            assert segmenter.snapshot().startswith(bytes([100]) * 4)  # önyuvarlanma ham
            assert bytes([index]) * 4 not in segmenter.snapshot()
    assert segment is not None
    assert segment.pcm.startswith(bytes([100]) * 4)  # konuşma öncesi (pre-roll) de ham
    assert all(chunk >= 100 for chunk in segment.pcm)  # temizlenmiş bayt yok
    # Ham verilmezse (gürültü engelleme kapalı) davranış değişmez.
    plain = AudioSegmenter(config, FakeVAD(voiced))
    for index in range(len(voiced)):
        result = plain.push(bytes([index]) * 4, float(index))
    assert result is not None and result.pcm.startswith(bytes([0]) * 4)


async def test_wake_ack_keeps_microphone_open_and_strips_own_words():
    class CountingMic(FakeMic):
        paused = 0

        def pause(self):
            self.paused += 1

    mic = CountingMic()
    runner = FakeRunner()
    controller = VoiceController(
        runner, VoiceConfig(), mic, FakeVAD([]),
        FakeRecognizer(["Artemis", "Seni dinliyorum, saat kaç"]),
        FakeTTS(), FakeSink(), clock=lambda: 12.0,
    )
    try:
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 10, 11))
        await controller._settle_active()
        assert mic.paused == 0
        # Konuşma "Dinliyorum" ile üst üste bindi; yalnız kullanıcının sözü komut olur.
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 12.1, 13))
        await controller._settle_active()
        assert runner.commands == ["saat kaç"]
    finally:
        await controller.close()


async def test_structured_telemetry_keeps_original_generation_after_rejected_noise():
    ready, release = asyncio.Event(), asyncio.Event()

    class DelayedTTS(FakeTTS):
        async def stream(self, _text, _cancelled):
            ready.set()
            await release.wait()
            yield PCMChunk(b"\x01\x00")

    events = []
    controller = VoiceController(
        FakeRunner(), VoiceConfig(), FakeMic(), FakeVAD([]),
        FakeRecognizer(["artemis saat kaç", ""]), DelayedTTS(), FakeSink(),
        on_event=events.append,
    )
    try:
        await controller._handle_utterance(AudioSegment(b"a", monotonic(), monotonic()))
        await ready.wait()
        await controller._handle_utterance(AudioSegment(b"b", monotonic(), monotonic()))
        release.set()
        await controller._settle_active()
        pcm = [event for event in events if event.stage == "first_pcm"]
        assert len(pcm) == 1 and pcm[0].utterance_id == pcm[0].generation_id == 1
        rejected = [event for event in events if event.outcome == "rejected"]
        assert rejected[0].utterance_id == 2 and rejected[0].reason == "empty_transcript"
        assert not controller.runner.cancelled
    finally:
        await controller.close()


async def test_ack_has_own_outcome_and_no_task_first_pcm():
    events = []
    legacy = []
    controller = VoiceController(
        FakeRunner(), VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer(["artemis"]),
        FakeTTS(), FakeSink(), on_event=events.append,
        on_timing=lambda stage, timestamp: legacy.append(stage),
    )
    try:
        await controller._handle_utterance(AudioSegment(b"a", monotonic(), monotonic()))
        await controller._settle_active()
        assert events[-1].outcome == "ack" and events[-1].response_kind == "ack"
        assert all(event.response_kind == "ack" for event in events if event.stage == "first_pcm")
        assert "first_pcm" not in legacy and not controller.runner.commands
    finally:
        await controller.close()


async def test_early_sink_return_closes_underlying_synthesizer_iterator():
    finalized = asyncio.Event()

    class TrackingTTS(FakeTTS):
        async def stream(self, _text, _cancelled):
            try:
                yield PCMChunk(b"\x01\x00")
                await asyncio.Event().wait()
            finally:
                finalized.set()

    class EarlySink(FakeSink):
        async def play(self, chunks, cancelled, on_first_pcm):
            await anext(chunks)
            on_first_pcm()

    controller = VoiceController(FakeRunner(), VoiceConfig(), FakeMic(), FakeVAD([]),
                                 FakeRecognizer([]), TrackingTTS(), EarlySink())
    try:
        await controller._run_and_speak("deneme")
        assert finalized.is_set()
    finally:
        await controller.close()


async def test_capture_continues_during_slow_final_and_overload_is_visible():
    started, release, captured = asyncio.Event(), asyncio.Event(), asyncio.Event()
    events, heard = [], []
    runner = FakeRunner()

    class Slow(FakeRecognizer):
        async def transcribe(self, pcm):
            started.set()
            await release.wait()
            return 'Artemis saat kaç'

    class Mic(FakeMic):
        dropped_frames = 3

        async def frames(self):
            for _ in range(7):
                yield AudioFrame(b'a', monotonic())
            await started.wait()
            # STT hâlâ beklerken 4 söz daha yakalanır; son ikisi açıkça reddedilir.
            for _ in range(28):
                yield AudioFrame(b'a', monotonic())
            captured.set()
            await asyncio.Future()

    controller = VoiceController(
        runner, VoiceConfig(pre_roll_ms=0, end_silence_ms=100), Mic(),
        FakeVAD(([True] * 2 + [False] * 5) * 5), Slow([]), FakeTTS(), FakeSink(),
        on_event=events.append, on_transcript=heard.append,
    )
    interrupted: list[int] = []
    original_interrupt = controller._interrupt_output

    async def spy_interrupt(uid: int) -> None:
        interrupted.append(uid)
        await original_interrupt(uid)

    controller._interrupt_output = spy_interrupt  # type: ignore[method-assign]
    task = asyncio.create_task(controller.run())
    try:
        await asyncio.wait_for(captured.wait(), 1)
        assert not release.is_set()
        assert controller._segments.qsize() == 2
        assert sum(e.reason == 'stt_queue_full' for e in events) == 2
        assert any('ses karesi kayboldu' in text for text in heard)
        controller.pause_for_approval()
        controller.resume_after_approval()
        release.set()
        await asyncio.wait_for(controller._segments.join(), 1)
        assert runner.commands == []  # Onay öncesi çözülen eski söz yürütülmez.
        assert any(e.reason == 'capture_invalidated' for e in events)
        assert interrupted == []  # K12 S1: geçersiz söz ekrandaki onayı/çıktıyı kesmez
    finally:
        controller.request_stop()
        await asyncio.wait_for(task, 1)


async def test_stale_capture_after_cloud_stt_does_not_interrupt_output():
    # K12 S1: bulut STT beklerken yakalama geçersizleşirse ekrandaki çıktı/onay kesilmez.
    runner = FakeRunner()
    interrupted: list[int] = []
    controller = VoiceController(
        runner, VoiceConfig(), FakeMic(), FakeVAD([]), FakeRecognizer(["Artemis saat kaç"]),
        FakeTTS(), FakeSink(), cloud_recognizer=object(),
    )

    async def stale_cloud(uid, segment, command):
        controller._capture_epoch += 1
        return command

    async def spy_interrupt(uid):
        interrupted.append(uid)

    controller._cloud_command = stale_cloud  # type: ignore[method-assign]
    controller._interrupt_output = spy_interrupt  # type: ignore[method-assign]
    try:
        await controller._handle_utterance(AudioSegment(b"\x00\x00", 0, 1))
        await controller._settle_active()
        assert interrupted == [] and runner.commands == []
    finally:
        await controller.close()


@pytest.mark.parametrize("wake", ["Ali", "Veli", "Mavi Ada"])
def test_custom_name_is_independent_from_artemis_brand(wake: str) -> None:
    assert find_wake_word(f"{wake} tarayıcı aç", wake) == (0, len(wake))
    assert find_wake_word("Artemis tarayıcı aç", wake) is None
    assert find_wake_word("Alim tarayıcı aç", "Ali") is None


class _RecordingAudit:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object]]] = []

    def emit(self, event: str, **fields: object) -> None:
        self.records.append((event, fields))


class _RecordingTTS:
    def __init__(self, chunk: bytes = b"\x01\x00", *, emit_allowed: bool = False,
                 audit: _RecordingAudit | None = None) -> None:
        self.calls: list[str] = []
        self.chunk = chunk
        self.emit_allowed = emit_allowed
        self.audit = audit
        self.closed = False

    async def stream(self, text: str, _cancelled: asyncio.Event):
        self.calls.append(text)
        if self.emit_allowed and self.audit is not None:
            self.audit.emit("cloud_tts_transfer", service="cloud", allowed=True)
        yield PCMChunk(self.chunk)

    async def close(self) -> None:
        self.closed = True


async def test_private_answer_with_remote_and_local_tts_uses_local_only() -> None:
    audit = _RecordingAudit()
    remote = _RecordingTTS(b"\x01\x00", emit_allowed=True, audit=audit)
    local = _RecordingTTS(b"\x02\x00")
    sink = FakeSink()

    async def run_command(_text: str):
        return SimpleNamespace(
            text="Gizli cevap",
            stop_reason="completed",
            turn_id="t1",
            phases=(),
            tool_calls=[],
            record=SimpleNamespace(answer_private=True),
        )

    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(tts_backend="cloud"),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        remote,
        sink,
        run_command=run_command,
        local_synthesizer=local,
        audit=audit,  # type: ignore[arg-type]
    )
    try:
        await controller._run_and_speak("oku")
        assert remote.calls == []
        assert local.calls == ["Gizli cevap"]
        assert sink.chunks == [b"\x02\x00"]
        assert len(audit.records) == 1
        event, fields = audit.records[0]
        assert event == "cloud_tts_transfer"
        assert fields["allowed"] is False and fields["reason"] == "private"
        assert not any(f.get("allowed") is True for _, f in audit.records)
    finally:
        await controller.close()


async def test_private_answer_with_remote_and_no_local_tts_blocks_and_notices() -> None:
    audit = _RecordingAudit()
    remote = _RecordingTTS(b"\x01\x00", emit_allowed=True, audit=audit)
    sink = FakeSink()
    notices: list[str] = []
    states: list[str] = []
    secret = "Çok gizli şifre 9876"

    async def run_command(_text: str):
        return SimpleNamespace(
            text=secret,
            stop_reason="completed",
            turn_id="t1",
            phases=(),
            tool_calls=[],
            record=SimpleNamespace(answer_private=True),
        )

    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(tts_backend="edge"),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        remote,
        sink,
        run_command=run_command,
        on_transcript=notices.append,
        on_state=states.append,
        local_synthesizer=None,
        audit=audit,  # type: ignore[arg-type]
    )
    try:
        await controller._run_and_speak("oku")
        assert remote.calls == []
        assert sink.chunks == []
        assert "speaking" not in states
        assert notices == ["Bu yanıt gizli içerik taşıdığı için bulut sesine gönderilmedi."]
        assert secret not in notices[0] and "9876" not in notices[0]
        assert len(audit.records) == 1
        assert audit.records[0][1]["allowed"] is False
        assert audit.records[0][1]["reason"] == "private"
        assert not any(f.get("allowed") is True for _, f in audit.records)
    finally:
        await controller.close()


async def test_non_private_answer_with_piper_is_unchanged() -> None:
    audit = _RecordingAudit()
    sink = FakeSink()

    async def run_command(_text: str):
        return SimpleNamespace(
            text="Saat 12",
            stop_reason="completed",
            turn_id="t1",
            phases=(),
            tool_calls=[],
            record=SimpleNamespace(answer_private=False),
        )

    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(tts_backend="piper"),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        FakeTTS(),
        sink,
        run_command=run_command,
        audit=audit,  # type: ignore[arg-type]
    )
    try:
        await controller._run_and_speak("saat kaç")
        assert sink.chunks == [b"\x01\x00"]
        assert audit.records == []
    finally:
        await controller.close()


def _stream_push(stream: object, delta: str) -> None:
    for name in ("push", "append", "add", "write", "put", "send", "on_text", "on_delta"):
        method = getattr(stream, name, None)
        if callable(method):
            method(delta)
            return
    if callable(stream):
        stream(delta)
        return
    known = {"sentences", "finish", "close", "reset", "flush", "clear"}
    for name in dir(stream):
        if name.startswith("_") or name in known:
            continue
        method = getattr(stream, name, None)
        if callable(method):
            method(delta)
            return
    raise AssertionError("SpeechStream metin besleme metodu bulunamadı.")


async def test_streamed_remote_private_holds_sentences_and_never_calls_remote() -> None:
    audit = _RecordingAudit()
    remote = _RecordingTTS(b"\x01\x00", emit_allowed=True, audit=audit)
    local = _RecordingTTS(b"\x02\x00")
    sink = FakeSink()
    checked_during_stream: list[tuple[list[str], list[str]]] = []
    first = "Bu oldukça uzun ve akış sırasında hemen hazır olması gereken birinci cümledir."
    second = "İkinci cümle."
    full_text = f"{first} {second}"

    async def run_command(_text: str, stream=None):
        assert stream is not None
        _stream_push(stream, f"{first} ")
        await asyncio.sleep(0)
        checked_during_stream.append((list(remote.calls), list(local.calls)))
        _stream_push(stream, second)
        await asyncio.sleep(0)
        checked_during_stream.append((list(remote.calls), list(local.calls)))
        return SimpleNamespace(
            text=full_text,
            stop_reason="completed",
            turn_id="t1",
            phases=(),
            tool_calls=[],
            record=SimpleNamespace(answer_private=True),
        )

    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(tts_backend="cloud"),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        remote,
        sink,
        run_command=run_command,
        stream_responses=True,
        local_synthesizer=local,
        audit=audit,  # type: ignore[arg-type]
    )
    try:
        await controller._run_and_speak("oku")
        assert checked_during_stream == [([], []), ([], [])]
        assert remote.calls == []
        assert local.calls
        assert " ".join(local.calls) == full_text
        assert sink.chunks == [b"\x02\x00"] * len(local.calls)
        assert len(audit.records) == 1
        assert audit.records[0][1]["allowed"] is False
        assert audit.records[0][1]["reason"] == "private"
    finally:
        await controller.close()


async def test_streamed_remote_non_private_holds_until_end_then_speaks_via_remote() -> None:
    audit = _RecordingAudit()
    remote = _RecordingTTS(b"\x01\x00", emit_allowed=True, audit=audit)
    local = _RecordingTTS(b"\x02\x00")
    sink = FakeSink()
    checked_during_stream: list[list[str]] = []

    async def run_command(_text: str, stream=None):
        assert stream is not None
        _stream_push(stream, "Açık cümle. ")
        await asyncio.sleep(0)
        checked_during_stream.append(list(remote.calls))
        return SimpleNamespace(
            text="Açık cümle.",
            stop_reason="completed",
            turn_id="t1",
            phases=(),
            tool_calls=[],
            record=SimpleNamespace(answer_private=False),
        )

    controller = VoiceController(
        FakeRunner(),
        VoiceConfig(tts_backend="cloud"),
        FakeMic(),
        FakeVAD([]),
        FakeRecognizer([]),
        remote,
        sink,
        run_command=run_command,
        stream_responses=True,
        local_synthesizer=local,
        audit=audit,  # type: ignore[arg-type]
    )
    try:
        await controller._run_and_speak("anlat")
        assert checked_during_stream == [[]]
        assert remote.calls == ["Açık cümle."]
        assert local.calls == []
        assert sink.chunks == [b"\x01\x00"]
        assert audit.records == [("cloud_tts_transfer", {"service": "cloud", "allowed": True})]
    finally:
        await controller.close()


async def test_factory_remote_backend_builds_local_synthesizer_regardless_of_fallback(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from artemis.channels.voice import factory
    from artemis.channels.voice.adapters import FallbackSynthesizer
    from artemis.channels.voice.cloud_tts import CloudSpeechSynthesizer
    from artemis.config.settings import EndpointConfig, Settings

    model_file = tmp_path / "tr_TR.onnx"
    model_file.write_bytes(b"fake")

    class FakeWhisper:
        def __init__(self, _cfg) -> None:
            pass

        def prepare(self) -> None:
            return None

    class FakePiper:
        def __init__(self, _cfg) -> None:
            self.closed = False

        def prepare(self) -> None:
            return None

        async def stream(self, _text: str, _cancelled: asyncio.Event):
            yield PCMChunk(b"\x02\x00")

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(factory, "FasterWhisperRecognizer", FakeWhisper)
    monkeypatch.setattr(factory, "PiperSynthesizer", FakePiper)
    monkeypatch.setattr(factory, "build_vad", lambda _v, _cb: FakeVAD([]))
    monkeypatch.setattr(factory, "build_turn_detector", lambda _v, _cb: None)

    for fallback in (False, True):
        settings = Settings(
            persist_memory=False,
            endpoints={"bulut": EndpointConfig(base_url="http://127.0.0.1:1/v1", api_key=False)},
            voice=VoiceConfig(
                tts_backend="cloud",
                tts_cloud_endpoint="bulut",
                tts_cloud_model="kokoro:free",
                allow_cloud_tts_text=True,
                tts_local_fallback=fallback,
                piper_model=model_file,
                stt_model=model_file,
                echo_cancellation=False,
                noise_suppression=False,
                live_transcript=False,
                turn_detection=False,
                game_mode=False,
                stt_alias_hotwords=False,
            ),
        )
        audit = _RecordingAudit()
        runtime = SimpleNamespace(settings=settings, audit=audit, runner=FakeRunner())
        controller = await factory.build_voice_controller(
            runtime,  # type: ignore[arg-type]
            lambda t: FakeRunner().run(t),
            lambda _s: None,
            microphone=FakeMic(),
            sink=FakeSink(),
        )
        try:
            assert isinstance(controller._local_synthesizer, FakePiper)
            assert controller._audit is audit
            if fallback:
                assert isinstance(controller.synthesizer, FallbackSynthesizer)
            else:
                assert isinstance(controller.synthesizer, CloudSpeechSynthesizer)
        finally:
            await controller.close()
