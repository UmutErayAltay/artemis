"""Ses izi (ADR 0107) birim, denetleyici ve fabrika testleri; indirme ve gerçek ses yok."""

from __future__ import annotations

import asyncio
import hashlib
import json
import struct
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from artemis.brain.agent_loop import RunResult
from artemis.channels.steering import needs_yes
from artemis.channels.voice import factory
from artemis.channels.voice import speaker as speaker_module
from artemis.channels.voice.core import AudioSegment, PCMChunk, VoiceController
from artemis.channels.voice.metrics import timing_report
from artemis.channels.voice.speaker import (
    MAX_SAMPLES,
    MIN_SAMPLES,
    MIN_SECONDS,
    MODEL_FILE,
    MODEL_REPO,
    MODEL_REVISION,
    PRINT_FILENAME,
    READY_SAMPLES,
    SAMPLE_RATE,
    SpeakerEmbedder,
    SpeakerPrint,
    SpeakerVerifier,
    speaker_print_path,
)
from artemis.config.settings import VoiceConfig
from artemis.memory.protect import PLAIN_PREFIX, PREFIX, PlainProtector, UnreadableMemory

try:
    import numpy as _real_numpy
except ImportError:
    _real_numpy = None

# 1.0 saniyelik 16 kHz int16 PCM (32000 bayt); sahte çıkarıcı ilk baytlardan konuşmacıyı ayırt eder.
OWNER_PCM = b"\x11\x00" * MIN_SAMPLES
OTHER_PCM = b"\x22\x00" * MIN_SAMPLES
SHORT_PCM = b"\x11\x00" * (MIN_SAMPLES - 1)

OWNER_VEC = (1.0, 0.0, 0.0, 0.0)
OTHER_VEC = (0.0, 1.0, 0.0, 0.0)


class _FakeProtector:
    encrypts: bool = True

    def protect(self, text: str) -> str:
        return "fake1:" + text[::-1]

    def unprotect(self, text: str) -> str:
        if text.startswith("fake1:"):
            return text[len("fake1:") :][::-1]
        if text.startswith(PLAIN_PREFIX):
            return text[len(PLAIN_PREFIX) :]
        if text.startswith(PREFIX):
            raise UnreadableMemory("Sahte koruyucu DPAPI önekini çözemez.")
        return text


class _FakeArray:
    def __init__(self, values: Any) -> None:
        self.values = list(values)

    def __len__(self) -> int:
        return len(self.values)

    def astype(self, _dtype: Any) -> _FakeArray:
        return self

    def __truediv__(self, other: float) -> _FakeArray:
        return _FakeArray([value / other for value in self.values])


class _FakeNumpy:
    int16 = "int16"
    float32 = "float32"

    @staticmethod
    def frombuffer(buffer: bytes, dtype: Any = None) -> _FakeArray:
        count = len(buffer) // 2
        return _FakeArray(struct.unpack(f"<{count}h", buffer[: count * 2]))


def _numpy_module() -> Any:
    return _real_numpy if _real_numpy is not None else _FakeNumpy


class _FakeStream:
    def __init__(self) -> None:
        self.waveforms: list[tuple[int, Any]] = []
        self.finished = False

    def accept_waveform(self, sample_rate: int, samples: Any) -> None:
        self.waveforms.append((sample_rate, samples))

    def input_finished(self) -> None:
        self.finished = True


class _FakeExtractorConfig:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs

    def validate(self) -> bool:
        return True


class _FakeExtractor:
    def __init__(self, config: _FakeExtractorConfig, vector: tuple[float, ...]) -> None:
        self.config = config
        self.vector = vector
        self.streams: list[_FakeStream] = []

    def create_stream(self) -> _FakeStream:
        stream = _FakeStream()
        self.streams.append(stream)
        return stream

    def is_ready(self, stream: _FakeStream) -> bool:
        return stream.finished and bool(stream.waveforms)

    def compute(self, _stream: _FakeStream) -> list[float]:
        return list(self.vector)


class _FakeSherpa:
    SpeakerEmbeddingExtractorConfig = _FakeExtractorConfig

    def __init__(self, vector: tuple[float, ...] = (3.0, 4.0, 0.0, 0.0)) -> None:
        self.vector = vector
        self.extractors: list[_FakeExtractor] = []

    def SpeakerEmbeddingExtractor(self, config: _FakeExtractorConfig) -> _FakeExtractor:
        extractor = _FakeExtractor(config, self.vector)
        self.extractors.append(extractor)
        return extractor


class _FakeEmbedder:
    """PCM içeriğine göre sabit birim vektör döndüren veya hata fırlatan sahte çıkarıcı."""

    def __init__(
        self,
        *,
        error: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self.error = error
        self.delay = delay
        self.calls: list[bytes] = []
        self.closed = False

    def prepare(self) -> None:
        pass

    def embed(self, pcm16: bytes) -> tuple[float, ...] | None:
        self.calls.append(pcm16)
        if self.delay:
            threading.Event().wait(self.delay)
        if self.error is not None:
            raise self.error
        if len(pcm16) // 2 < MIN_SAMPLES:
            return None
        return OTHER_VEC if pcm16.startswith(b"\x22\x00") else OWNER_VEC

    def close(self) -> None:
        self.closed = True


class _FakeMic:
    async def frames(self) -> Any:
        if False:
            yield None

    def discard_pending(self) -> None:
        pass

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    async def close(self) -> None:
        pass


class _FakeVAD:
    def is_speech(self, _pcm: bytes) -> bool:
        return False


class _FakeRecognizer:
    def __init__(self, texts: list[str]) -> None:
        self.texts = iter(texts)

    async def transcribe(self, _pcm: bytes) -> str:
        return next(self.texts, "")

    async def transcribe_partial(self, _pcm: bytes) -> str:
        return ""


class _FakeSteering:
    def __init__(self, active: bool = False) -> None:
        self.active = active
        self.unsure = False

    def answers(self, _text: str) -> bool:
        return False

    def speech_started(self) -> None:
        pass


class _FakeRunner:
    def __init__(self, *, steered: bool = False) -> None:
        self.steering = _FakeSteering(active=steered)
        self.commands: list[str] = []
        self.unsure_seen: list[bool] = []

    def cancel_current(self) -> bool:
        return True

    async def run(self, text: str) -> RunResult:
        self.commands.append(text)
        self.unsure_seen.append(self.steering.unsure)
        return RunResult(text="tamam", stop_reason="completed", turn_id="t1")


class _FakeTTS:
    async def stream(self, _text: str, _cancelled: asyncio.Event) -> Any:
        yield PCMChunk(b"\x01\x00")

    async def close(self) -> None:
        pass


class _FakeSink:
    async def play(self, chunks: Any, _cancelled: asyncio.Event, on_first_pcm: Any) -> None:
        async for _chunk in chunks:
            on_first_pcm()

    async def close(self) -> None:
        pass


def _ready_print(tmp_path: Path, *, threshold: float = 0.4) -> SpeakerPrint:
    sp = SpeakerPrint(
        speaker_print_path(tmp_path), threshold=threshold, protector=_FakeProtector()
    )
    for _ in range(READY_SAMPLES):
        assert sp.learn(OWNER_VEC) is True
    assert sp.ready
    return sp


def _controller(
    texts: list[str],
    *,
    steered: bool = False,
    verifier: Any = None,
    config: VoiceConfig | None = None,
    clock: Any = None,
    events: list[Any] | None = None,
    timings: list[tuple[str, float]] | None = None,
    heard: list[str] | None = None,
) -> tuple[VoiceController, _FakeRunner]:
    runner = _FakeRunner(steered=steered)
    extra = {} if clock is None else {"clock": clock}
    controller = VoiceController(
        runner,
        config or VoiceConfig(frame_ms=20, pre_roll_ms=0, end_silence_ms=100),
        _FakeMic(),
        _FakeVAD(),
        _FakeRecognizer(texts),
        _FakeTTS(),
        _FakeSink(),
        speaker_verifier=verifier,
        on_event=None if events is None else events.append,
        on_timing=None if timings is None else (lambda k, v: timings.append((k, v))),
        on_transcript=None if heard is None else heard.append,
        **extra,
    )
    return controller, runner


# --- SpeakerEmbedder birim testleri ------------------------------------------------------


def test_embedder_prepare_verifies_sha256_and_normalizes_vector(tmp_path: Path) -> None:
    model_bytes = b"fake-campplus-onnx-bytes"
    digest = hashlib.sha256(model_bytes).hexdigest()
    calls: list[tuple[str, str, str]] = []

    def download(*, repo_id: str, filename: str, revision: str) -> str:
        calls.append((repo_id, filename, revision))
        target = tmp_path / filename
        target.write_bytes(model_bytes)
        return str(target)

    sherpa = _FakeSherpa(vector=(3.0, 4.0, 0.0, 0.0))
    embedder = SpeakerEmbedder(
        expected_sha256=digest,
        expected_size=len(model_bytes),
        modules=(_numpy_module(), sherpa, download),
    )
    embedder.prepare()
    assert calls == [(MODEL_REPO, MODEL_FILE, MODEL_REVISION)]
    assert len(sherpa.extractors) == 1
    assert sherpa.extractors[0].config.kwargs["provider"] == "cpu"
    assert sherpa.extractors[0].config.kwargs["num_threads"] == 1

    # Tek kalan son bayt görmezden gelinir; çıktı birim vektördür.
    vector = embedder.embed(OWNER_PCM + b"\xff")
    assert vector is not None
    assert vector == pytest.approx((0.6, 0.8, 0.0, 0.0))
    stream = sherpa.extractors[0].streams[-1]
    assert stream.finished and stream.waveforms[0][0] == SAMPLE_RATE
    embedder.close()
    embedder.close()


def test_embedder_sha_mismatch_raises_runtime_error_before_loading(tmp_path: Path) -> None:
    def download(*, repo_id: str, filename: str, revision: str) -> str:
        target = tmp_path / filename
        target.write_bytes(b"corrupted-model")
        return str(target)

    sherpa = _FakeSherpa()
    embedder = SpeakerEmbedder(modules=(_numpy_module(), sherpa, download))
    with pytest.raises(RuntimeError, match="sha256"):
        embedder.prepare()
    assert sherpa.extractors == []


def test_embedder_short_audio_returns_none(tmp_path: Path) -> None:
    model_bytes = b"onnx"
    digest = hashlib.sha256(model_bytes).hexdigest()

    def download(*, repo_id: str, filename: str, revision: str) -> str:
        target = tmp_path / filename
        target.write_bytes(model_bytes)
        return str(target)

    sherpa = _FakeSherpa(vector=(1.0, 0.0))
    embedder = SpeakerEmbedder(
        expected_sha256=digest,
        expected_size=len(model_bytes),
        modules=(_numpy_module(), sherpa, download),
    )
    embedder.prepare()
    assert MIN_SECONDS == 1.0
    assert embedder.embed(SHORT_PCM) is None
    assert embedder.embed(b"") is None
    assert sherpa.extractors[0].streams == []
    assert embedder.embed(OWNER_PCM) == pytest.approx((1.0, 0.0))


def test_embedder_unprepared_raises() -> None:
    embedder = SpeakerEmbedder()
    with pytest.raises(RuntimeError, match="prepare"):
        embedder.embed(OWNER_PCM)


# --- SpeakerPrint birim testleri ---------------------------------------------------------


def test_readiness_and_outlier_drop(tmp_path: Path) -> None:
    path = speaker_print_path(tmp_path)
    sp = SpeakerPrint(path, threshold=0.4, protector=_FakeProtector())
    for idx in range(READY_SAMPLES - 1):
        assert sp.learn(OWNER_VEC) is True
        assert sp.count == idx + 1
        assert sp.ready is False
        assert sp.similarity(OWNER_VEC) is None
        assert sp.matches(OWNER_VEC) is None

    # 10. örnek aykırı (başka konuşmacı): elenir, 9 kalır ve hazır olmaz.
    assert sp.learn(OTHER_VEC) is False
    assert sp.count == READY_SAMPLES - 1
    assert sp.ready is False
    assert sp.matches(OWNER_VEC) is None

    # 10. uyumlu örnek gelince 10 kalır ve hazır olur.
    assert sp.learn(OWNER_VEC) is True
    assert sp.count == READY_SAMPLES
    assert sp.ready is True
    assert sp.similarity(OWNER_VEC) == pytest.approx(1.0)
    assert sp.matches(OWNER_VEC) is True
    assert sp.matches(OTHER_VEC) is False

    # Yeniden yüklenince aynı durum korunur.
    reloaded = SpeakerPrint(path, threshold=0.4, protector=_FakeProtector())
    assert reloaded.ready is True and reloaded.count == READY_SAMPLES
    assert reloaded.matches(OWNER_VEC) is True


def test_later_learning_gate(tmp_path: Path) -> None:
    sp = _ready_print(tmp_path, threshold=0.4)
    assert sp.learn(OTHER_VEC) is False
    assert sp.count == READY_SAMPLES
    assert sp.similarity(OWNER_VEC) == pytest.approx(1.0)

    assert sp.learn((0.9, 0.43, 0.0, 0.0)) is True
    assert sp.count == READY_SAMPLES + 1


def test_max_20_replaces_oldest(tmp_path: Path) -> None:
    path = speaker_print_path(tmp_path)
    sp = SpeakerPrint(path, threshold=0.4, protector=_FakeProtector())
    early = (0.8, 0.6, 0.0, 0.0)
    later = (1.0, 0.0, 0.0, 0.0)
    for _ in range(READY_SAMPLES):
        assert sp.learn(early) is True
    assert sp.ready and sp.count == READY_SAMPLES

    # 10 yeni örnek -> toplam 20.
    for _ in range(MAX_SAMPLES - READY_SAMPLES):
        assert sp.learn(later) is True
    assert sp.count == MAX_SAMPLES
    assert sp.similarity(later) is not None and sp.similarity(later) < 0.99

    # 10 örnek daha -> en eski 10 (`early`) düşer, en çok 20 kalır.
    for _ in range(READY_SAMPLES):
        assert sp.learn(later) is True
    assert sp.count == MAX_SAMPLES
    assert sp.similarity(later) == pytest.approx(1.0)


def test_reset_clears_file_and_state(tmp_path: Path) -> None:
    sp = _ready_print(tmp_path)
    assert sp.path.exists()
    sp.reset()
    assert not sp.path.exists()
    assert sp.count == 0 and sp.ready is False and sp.corrupt is False
    assert sp.matches(OWNER_VEC) is None
    assert sp.learn(OWNER_VEC) is True
    assert sp.count == 1


@pytest.mark.parametrize(
    "raw_content",
    [
        "{bozuk json",
        json.dumps({"version": 1, "data": f"{PREFIX}tampered-ciphertext"}),
        json.dumps({"version": 99, "data": "x"}),
    ],
)
def test_corrupt_or_undecryptable_file_not_silently_replaced(
    tmp_path: Path, raw_content: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / PRINT_FILENAME
    path.write_text(raw_content, encoding="utf-8")

    with caplog.at_level("WARNING"):
        sp = SpeakerPrint(path, threshold=0.4, protector=PlainProtector())

    assert sp.corrupt is True
    assert sp.error is not None
    assert sp.ready is False
    assert sp.count == 0
    assert sp.matches(OWNER_VEC) is None
    assert sp.similarity(OWNER_VEC) is None
    assert any("okunamadı" in record.message for record in caplog.records)

    # Bozuk dosya sessizce ezilmez.
    assert sp.learn(OWNER_VEC) is False
    assert path.read_text(encoding="utf-8") == raw_content

    # Sıfırla çağrılana kadar kapalı kalır; sıfırlanınca yeniden öğrenir.
    sp.reset()
    assert not path.exists()
    assert sp.corrupt is False
    assert sp.learn(OWNER_VEC) is True
    assert sp.count == 1


def test_no_audio_or_text_written_to_disk(tmp_path: Path) -> None:
    path = speaker_print_path(tmp_path)
    protector = PlainProtector()
    sp = SpeakerPrint(path, threshold=0.4, protector=protector)
    verifier = SpeakerVerifier(_FakeEmbedder(), sp)  # type: ignore[arg-type]

    marked_pcm = b"RAW_AUDIO_SECRET" * (MIN_SAMPLES // 8)
    assert verifier.learn(marked_pcm) is True

    raw_bytes = path.read_bytes()
    assert b"RAW_AUDIO_SECRET" not in raw_bytes
    envelope = json.loads(raw_bytes.decode("utf-8"))
    payload = json.loads(protector.unprotect(envelope["data"]))
    assert set(payload) == {"version", "ready", "vectors"}
    assert len(payload["vectors"]) == 1
    assert all(isinstance(val, float) for val in payload["vectors"][0])


def test_voice_config_defaults_and_threshold_validation() -> None:
    cfg = VoiceConfig()
    assert cfg.speaker_print is False
    assert cfg.speaker_threshold == 0.4
    with pytest.raises(ValidationError):
        VoiceConfig(speaker_threshold=0.0)
    with pytest.raises(ValidationError):
        VoiceConfig(speaker_threshold=1.0)


# --- VoiceController testleri ------------------------------------------------------------


async def test_another_voice_rejected_only_when_overheard(tmp_path: Path) -> None:
    verifier = SpeakerVerifier(_FakeEmbedder(), _ready_print(tmp_path))  # type: ignore[arg-type]
    events: list[Any] = []
    timings: list[tuple[str, float]] = []
    heard: list[str] = []

    controller, runner = _controller(
        ["sekmeyi aç", "sekmeyi aç"],
        steered=True,
        verifier=verifier,
        events=events,
        timings=timings,
        heard=heard,
    )
    try:
        # Bilgisayar kipinde uyandırmasız başka ses -> reddedilir.
        await controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        await controller._settle_active()
        assert runner.commands == []
        terminals = [e for e in events if e.stage == "terminal"]
        assert [(e.outcome, e.reason) for e in terminals] == [("rejected", "other_speaker")]
        assert any("Başka ses" in line for line in heard)
        sim_timings = [val for name, val in timings if name == "speaker_similarity"]
        assert sim_timings == [pytest.approx(0.0)]
        # metrics.py beyaz listesi other_speaker nedenini korur.
        report = timing_report(events)
        assert report["utterances"][0]["reason"] == "other_speaker"

        # Aynı kipte sahibin sesi -> kabul edilir.
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 5.0, 6.0))
        await controller._settle_active()
        assert runner.commands == ["sekmeyi aç"]
        sim_timings = [val for name, val in timings if name == "speaker_similarity"]
        assert sim_timings[-1] == pytest.approx(1.0)
    finally:
        await controller.close()

    # Kesintisiz kipte (bilgisayar kipi kapalı) başka ses reddedilmez.
    cont_controller, cont_runner = _controller(
        ["saat kaç"],
        steered=False,
        verifier=SpeakerVerifier(
            _FakeEmbedder(), _ready_print(tmp_path)  # type: ignore[arg-type]
        ),
        config=VoiceConfig(continuous_mode=True),
    )
    try:
        await cont_controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        await cont_controller._settle_active()
        assert cont_runner.commands == ["saat kaç"]
    finally:
        await cont_controller.close()


async def test_wake_word_command_never_rejected(tmp_path: Path) -> None:
    verifier = SpeakerVerifier(_FakeEmbedder(), _ready_print(tmp_path))  # type: ignore[arg-type]
    controller, runner = _controller(["Artemis sekmeyi aç"], steered=True, verifier=verifier)
    try:
        await controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        await controller._settle_active()
        assert runner.commands == ["sekmeyi aç"]
    finally:
        await controller.close()


@pytest.mark.parametrize("stop_text", ["dur", "iptal", "kontrol bende"])
async def test_stop_word_never_rejected(tmp_path: Path, stop_text: str) -> None:
    verifier = SpeakerVerifier(_FakeEmbedder(), _ready_print(tmp_path))  # type: ignore[arg-type]
    controller, runner = _controller([stop_text], steered=True, verifier=verifier)
    try:
        await controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        await controller._settle_active()
        assert runner.commands == [stop_text]
    finally:
        await controller.close()


async def test_not_ready_short_audio_and_error_paths_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Hazır değil -> başka ses olduğu gibi geçer.
    not_ready = SpeakerPrint(speaker_print_path(tmp_path), protector=_FakeProtector())
    not_ready.learn(OWNER_VEC)
    controller, runner = _controller(
        ["sekmeyi aç"],
        steered=True,
        verifier=SpeakerVerifier(_FakeEmbedder(), not_ready),  # type: ignore[arg-type]
    )
    try:
        await controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        await controller._settle_active()
        assert runner.commands == ["sekmeyi aç"]
    finally:
        await controller.close()

    # Kısa ses (< 1 sn) -> belirsiz (None), olduğu gibi geçer.
    ready_dir = tmp_path / "ready"
    short_controller, short_runner = _controller(
        ["sekmeyi aç"],
        steered=True,
        verifier=SpeakerVerifier(
            _FakeEmbedder(), _ready_print(ready_dir)  # type: ignore[arg-type]
        ),
    )
    try:
        await short_controller._handle_utterance(AudioSegment(SHORT_PCM, 1.0, 1.5))
        await short_controller._settle_active()
        assert short_runner.commands == ["sekmeyi aç"]
    finally:
        await short_controller.close()

    # Çıkarıcı hatası -> komut olduğu gibi geçer, uyarı yalnızca bir kez yazılır.
    broken = SpeakerVerifier(
        _FakeEmbedder(error=RuntimeError("onnx boom")),  # type: ignore[arg-type]
        _ready_print(ready_dir),
    )
    err_controller, err_runner = _controller(
        ["sekmeyi aç", "aşağı kaydır"], steered=True, verifier=broken
    )
    with caplog.at_level("WARNING"):
        try:
            await err_controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
            await err_controller._settle_active()
            await err_controller._handle_utterance(AudioSegment(OTHER_PCM, 3.0, 4.0))
            await err_controller._settle_active()
        finally:
            await err_controller.close()
    assert err_runner.commands == ["sekmeyi aç", "aşağı kaydır"]
    warnings = [r for r in caplog.records if "Ses izi" in r.message]
    assert len(warnings) == 1


async def test_epoch_invalidation_during_speaker_check_cancels(tmp_path: Path) -> None:
    verifier = SpeakerVerifier(
        _FakeEmbedder(delay=0.05), _ready_print(tmp_path)  # type: ignore[arg-type]
    )
    events: list[Any] = []
    controller, runner = _controller(
        ["sekmeyi aç"], steered=True, verifier=verifier, events=events
    )
    try:
        task = asyncio.create_task(
            controller._handle_utterance(AudioSegment(OTHER_PCM, 1.0, 2.0))
        )
        await asyncio.sleep(0.01)
        controller.pause_for_approval()
        await task
        await controller._settle_active()
        assert runner.commands == []
        terminals = [e for e in events if e.stage == "terminal"]
        assert ("cancelled", "capture_invalidated") in [
            (e.outcome, e.reason) for e in terminals
        ]
        assert all(e.reason != "other_speaker" for e in terminals)
    finally:
        await controller.close()


async def test_learning_only_from_accepted_wake_word_commands(tmp_path: Path) -> None:
    sp = SpeakerPrint(speaker_print_path(tmp_path), protector=_FakeProtector())
    verifier = SpeakerVerifier(_FakeEmbedder(), sp)  # type: ignore[arg-type]
    now = [10.0]
    controller, runner = _controller(
        [
            "Artemis saat kaç",  # 1) kabul + uyandırma -> ÖĞRENİLİR
            "Artemis",  # 2) tek başına uyandırma -> öğrenilmez
            "saat kaç",  # 3) takip penceresi (uyandırmasız) -> öğrenilmez
            "Artemis saat kaç",  # 4) bas-konuş (ptt=True) -> öğrenilmez
            "sekmeyi aç",  # 5) bilgisayar kipi uyandırmasız -> öğrenilmez
            "tamam",  # 6) yankı -> öğrenilmez
            "Artemis saat kaç",  # 7) kendi çıktımız sırasında -> öğrenilmez
        ],
        steered=False,
        verifier=verifier,
        clock=lambda: now[0],
    )
    try:
        # 1) Uyandırma sözcüklü kabul edilen komut -> öğrenilir.
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 10.0, 11.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert runner.commands == ["saat kaç"]
        assert sp.count == 1

        # 2) Tek başına "Artemis" -> karşılık verir, öğrenmez.
        now[0] = 20.0
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 20.0, 21.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 1
        assert sp.count == 1

        # 3) Takip penceresindeki uyandırmasız söz -> çalışır ama öğrenmez.
        now[0] = 25.0
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 25.0, 26.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 2
        assert sp.count == 1

        # 4) Bas-konuş -> uyandırma sözcüğü içerse de öğrenmez.
        now[0] = 40.0
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 40.0, 41.5), ptt=True)
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 3
        assert sp.count == 1

        # 5) Bilgisayar kipi uyandırmasız söz -> çalışır ama öğrenmez.
        now[0] = 50.0
        runner.steering.active = True
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 50.0, 51.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 4
        assert sp.count == 1

        # 6) Kendi sesimizin yankısı -> öğrenmez.
        now[0] = 60.0
        controller._spoken_text = "tamam"
        controller._spoken_until = 70.0
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 60.0, 61.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 4
        assert sp.count == 1

        # 7) Kendi çıktımız sürerken uyandırmalı komut -> çalışır ama öğrenmez.
        now[0] = 65.0
        controller._output_active = True
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 65.0, 66.5))
        await controller._settle_active()
        await controller._settle_speaker()
        assert len(runner.commands) == 5
        assert sp.count == 1
    finally:
        await controller.close()


async def test_needs_yes_still_asked_for_matching_voice(tmp_path: Path) -> None:
    command = "yazdığımı sil"
    assert needs_yes(command) is True
    verifier = SpeakerVerifier(_FakeEmbedder(), _ready_print(tmp_path))  # type: ignore[arg-type]
    controller, runner = _controller([command], steered=True, verifier=verifier)
    try:
        await controller._handle_utterance(AudioSegment(OWNER_PCM, 1.0, 2.0))
        await controller._settle_active()
        assert runner.commands == [command]
        assert runner.unsure_seen == [True]
    finally:
        await controller.close()


# --- Factory testleri --------------------------------------------------------------------


async def test_factory_default_off_builds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("speaker_print kapalıyken SpeakerEmbedder kurulmamalı")

    monkeypatch.setattr(factory, "SpeakerEmbedder", forbidden)
    states: list[str] = []
    assert await factory.build_speaker_verifier(VoiceConfig(), tmp_path, states.append) is None
    assert states == []

    # build_voice_controller da varsayılan kapalıda hiçbir şey kurmaz.
    monkeypatch.setattr(
        factory,
        "FasterWhisperRecognizer",
        lambda _config: SimpleNamespace(prepare=lambda: None),
    )
    monkeypatch.setattr(
        factory,
        "PiperSynthesizer",
        lambda _config: SimpleNamespace(prepare=lambda: None),
    )
    monkeypatch.setattr(factory, "SoundDeviceMicrophone", lambda *_a, **_kw: object())
    monkeypatch.setattr(factory, "SoundDeviceSink", lambda: object())
    monkeypatch.setattr(factory, "WebRTCVAD", lambda _config: object())
    runtime = SimpleNamespace(
        settings=SimpleNamespace(voice=VoiceConfig(vad_backend="webrtc", turn_detection=False)),
        audit=object(),
        runner=object(),
    )
    controller = await factory.build_voice_controller(runtime, lambda _t: None, states.append)
    assert controller._speaker is None
    assert states == []


async def test_factory_prepare_failure_and_corrupt_file_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_prepare(self: Any) -> None:
        raise RuntimeError("pip install .[stream]")

    monkeypatch.setattr(factory.SpeakerEmbedder, "prepare", broken_prepare)
    states: list[str] = []
    voice = VoiceConfig(speaker_print=True)
    assert await factory.build_speaker_verifier(voice, tmp_path, states.append) is None
    assert states and states[0].startswith("speaker:unavailable:deps:")

    # Bozuk ses izi dosyası: model yüklenmeden dürüst durum bildirilir, dosya korunur.
    bad_file = speaker_print_path(tmp_path)
    bad_file.write_text("{bozuk", encoding="utf-8")
    corrupt_states: list[str] = []
    assert await factory.build_speaker_verifier(voice, tmp_path, corrupt_states.append) is None
    assert corrupt_states and corrupt_states[0].startswith("speaker:unavailable:corrupt:")
    assert bad_file.read_text(encoding="utf-8") == "{bozuk"


def test_print_erased_by_the_panel_is_dropped_by_the_running_voice(tmp_path: Path) -> None:
    """Panel ayrı nesneyle siler; ses o sırada açılıyor ya da öğreniyor olabilir."""
    running = _ready_print(tmp_path)
    SpeakerPrint(running.path, protector=_FakeProtector()).reset()
    assert running.similarity(OTHER_VEC) is None and not running.ready
    assert running.learn(OWNER_VEC) is True
    assert running.count == 1  # eski örnekler geri yazılmadı


def test_sample_spoken_before_a_reset_is_not_learned_after_it(tmp_path: Path) -> None:
    owner = _ready_print(tmp_path)

    class ResetMeanwhile(_FakeEmbedder):
        def embed(self, pcm16: bytes) -> tuple[float, ...] | None:
            owner.path.unlink()
            return super().embed(pcm16)

    verifier = SpeakerVerifier(ResetMeanwhile(), owner)  # type: ignore[arg-type]
    assert verifier.learn(OTHER_PCM) is False
    assert owner.count == 0 and not owner.path.exists()


def test_failed_first_save_is_not_mistaken_for_a_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sp = SpeakerPrint(speaker_print_path(tmp_path), protector=_FakeProtector())

    def locked(*_: object) -> None:
        raise PermissionError("kilitli")

    with monkeypatch.context() as patch:
        patch.setattr(speaker_module.os, "replace", locked)
        with pytest.raises(PermissionError):
            sp.learn(OWNER_VEC)
    sp.learn(OWNER_VEC)
    assert sp.count == 2


async def test_check_and_learn_failures_are_told_separately(tmp_path: Path) -> None:
    broken = SpeakerVerifier(
        _FakeEmbedder(error=RuntimeError("onnx")),  # type: ignore[arg-type]
        _ready_print(tmp_path),
    )
    controller, _runner = _controller([], steered=True, verifier=broken)
    told: list[str] = []
    controller.on_state = told.append
    try:
        for _ in range(2):
            await controller._check_speaker(OTHER_PCM)
            await controller._run_speaker_learn(OWNER_PCM)
    finally:
        await controller.close()
    assert [s for s in told if s.startswith("speaker:")] == [
        "speaker:unavailable:check:", "speaker:unavailable:learn:",
    ]
    pytest.importorskip("PySide6")
    from artemis.channels.desktop import window_events

    assert window_events._speaker_notice("check:") != window_events._speaker_notice("learn:")
