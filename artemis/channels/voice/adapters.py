"""İsteğe bağlı ses kitaplıklarının lazy adaptörleri."""

from __future__ import annotations

import asyncio
import gc
import importlib
import importlib.util
import io
import json
import logging
import math
import os
import queue
import shutil
import struct
import subprocess
import sys
import threading
import unicodedata
import wave
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import suppress
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

import httpx

from artemis.brain.emotion import strip_emotion_tags
from artemis.brain.providers import stored_endpoint_key
from artemis.channels.voice.core import (
    AudioFrame,
    PCMChunk,
    SpeechSynthesizer,
    is_ghost_transcript,
)
from artemis.config.paths import ema_sidecar_executable
from artemis.config.settings import EndpointConfig, VoiceConfig
from artemis.i18n import t
from artemis.safety.audit import AuditLog
from artemis.tools.platform import child_environment

logger = logging.getLogger(__name__)


_STALL_POLL_SECONDS = 0.5  # kuyruk beklemesi iptal/kapanışta bu kadar sürede serbest kalır
_STALL_SECONDS = 2.0  # bu kadar süre mikrofon geri çağrısı gelmezse akış kesilmiş sayılır


class EchoReferenceSink(Protocol):
    """Yankı referansına yazılan ses örneğini alır."""

    def feed(
        self,
        pcm: bytes,
        sample_rate: int,
        channels: int,
        sample_width: int,
    ) -> None:
        ...


# Kalıp listesi core'da: uyandırma sonrası kuyruk da aynı süzgeçten geçer.
__all__ = ["is_ghost_transcript"]


def is_repeating_transcript(text: str) -> bool:
    """Bütünü aynı kısa kalıbı en az üç kez dönen STT çıktısını reddeder."""
    words = "".join(char if char.isalnum() else " " for char in text.casefold()).split()
    if len(words) < 6:
        return False
    for period in range(1, min(12, len(words) // 3) + 1):
        matches = sum(word == words[index % period] for index, word in enumerate(words))
        if matches / len(words) >= 0.95:
            return True
    return False


def _edge_exception_types(edge_module: Any) -> tuple[type[Exception], ...]:
    exceptions = getattr(edge_module, "exceptions", None)
    if exceptions is None:
        try:
            exceptions = importlib.import_module("edge_tts.exceptions")
        except ImportError:
            exceptions = None
    classes: list[type[Exception]] = []
    for name in (
        "EdgeTTSException",
        "NoAudioReceived",
        "UnexpectedResponse",
        "UnknownResponse",
        "WebSocketError",
        "SkewAdjustmentError",
    ):
        error_type = getattr(exceptions, name, None)
        if isinstance(error_type, type) and issubclass(error_type, Exception):
            classes.append(error_type)
    try:
        aiohttp = importlib.import_module("aiohttp")
    except ImportError:
        pass
    else:
        client_error = getattr(aiohttp, "ClientError", None)
        if isinstance(client_error, type) and issubclass(client_error, Exception):
            classes.append(client_error)
    return tuple(classes)


def _audio_exception_types(module: Any) -> tuple[type[Exception], ...]:
    error_type = getattr(module, "PortAudioError", None)
    if isinstance(error_type, type) and issubclass(error_type, Exception):
        return (error_type,)
    return ()


class SoundDeviceMicrophone:
    """sounddevice callback'i bounded queue'ya mono PCM16 taşır (varsayılan 16 kHz).

    ``capture_rate`` (ör. 48000) gürültü engelleme içindir: aygıt bu hızda açılır, kareler
    ``AudioFrame.sample_rate`` ile işaretlenir ve ``DenoisedMicrophone`` 16 kHz'e indirir.
    Aygıt bu hızı açamazsa tek Türkçe uyarıyla 16 kHz yakalamaya dönülür.
    """

    def __init__(
        self,
        config: VoiceConfig,
        device: int | str | None = None,
        capture_rate: int | None = None,
    ) -> None:
        self.config = config
        self.device = device
        self.capture_rate = capture_rate or config.sample_rate
        self._rate = self.capture_rate
        self._queue: queue.Queue[AudioFrame | None] = queue.Queue(config.queue_frames)
        self._stream: Any = None
        self._paused = False
        self._discard_before = 0.0
        self._queue_lock = threading.Lock()
        self._audio_errors: tuple[type[Exception], ...] = ()
        self.dropped_frames = 0
        self._last_callback = monotonic()

    def _offer(self, pcm: bytes) -> None:
        with self._queue_lock:
            if self._paused:
                return
            if self._queue.full():
                with suppress(queue.Empty):
                    self._queue.get_nowait()
                self.dropped_frames += 1
            with suppress(queue.Full):
                self._queue.put_nowait(AudioFrame(pcm, monotonic(), self._rate))

    def _callback(self, data: bytes, _frames: int, _time_info: Any, status: Any) -> None:
        self._last_callback = monotonic()
        if status:
            logger.warning("Mikrofon akış durumu: %s", status)
        self._offer(bytes(data))

    async def frames(self) -> AsyncIterator[AudioFrame]:
        try:
            sounddevice = importlib.import_module("sounddevice")
        except ImportError as error:
            raise RuntimeError("Ses için `pip install .[voice]` kurulumu gerekli.") from error
        self._audio_errors = _audio_exception_types(sounddevice)
        try:
            self._open(sounddevice, self.capture_rate)
        except self._audio_errors as error:
            if self.capture_rate == self.config.sample_rate:
                raise RuntimeError("Mikrofon aygıtı açılamadı.") from error
            logger.warning(
                "Mikrofon %d Hz açılamadı (%s); gürültü engelleme için 16 kHz yakalamaya "
                "dönüldü (>8 kHz bilgi olmadan daha düşük kalite).",
                self.capture_rate, type(error).__name__,
            )
            self._close_failed_stream()
            self.capture_rate = self.config.sample_rate
            try:
                self._open(sounddevice, self.capture_rate)
            except self._audio_errors as retry_error:
                raise RuntimeError("Mikrofon aygıtı açılamadı.") from retry_error
        self._last_callback = monotonic()
        while True:
            try:
                frame = await asyncio.to_thread(self._queue.get, True, _STALL_POLL_SECONDS)
            except queue.Empty:
                # Duraklatılmışken de geri çağrı gelir (kareler atılır); gelmiyorsa aygıt
                # kopmuştur (USB mikrofon çekildi) ve arayüz sonsuza dek "dinliyor" kalırdı.
                if monotonic() - self._last_callback > _STALL_SECONDS:
                    raise OSError("Mikrofon sinyali kesildi.") from None
                continue
            if frame is None:
                return
            if frame.timestamp < self._discard_before:
                continue
            yield frame

    def _open(self, sounddevice: Any, rate: int) -> None:
        self._rate = rate
        self._stream = sounddevice.RawInputStream(
            samplerate=rate,
            blocksize=rate * self.config.frame_ms // 1000,
            channels=1,
            dtype="int16",
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()

    def _close_failed_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            for action in (stream.stop, stream.close):
                with suppress(*self._audio_errors, OSError, RuntimeError):
                    action()

    def discard_pending(self) -> None:
        with self._queue_lock:
            self._discard_before = monotonic()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def pause(self) -> None:
        with self._queue_lock:
            self._paused = True
            self._discard_before = monotonic()
        self.discard_pending()

    def resume(self) -> None:
        self.discard_pending()
        with self._queue_lock:
            self._discard_before = monotonic()
            self._paused = False

    async def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            cleanup_errors = self._audio_errors + (OSError, RuntimeError)
            try:
                await asyncio.to_thread(stream.stop)
            except cleanup_errors as error:
                logger.warning("Mikrofon akışı durmadı (%s).", type(error).__name__)
            try:
                await asyncio.to_thread(stream.close)
            except cleanup_errors as error:
                logger.warning("Mikrofon akışı kapatılamadı (%s).", type(error).__name__)
        self.discard_pending()
        with suppress(queue.Full):
            self._queue.put_nowait(None)


class WebRTCVAD:
    def __init__(self, config: VoiceConfig) -> None:
        try:
            webrtcvad = importlib.import_module("webrtcvad")
        except ImportError as error:
            raise RuntimeError(
                "WebRTC VAD bağımlılığı yüklü değil; `pip install .[voice]`."
            ) from error
        self._vad = webrtcvad.Vad(config.vad_aggressiveness)
        self._sample_rate = config.sample_rate
        self._frame_ms = config.frame_ms

    def is_speech(self, pcm: bytes) -> bool:
        return bool(self._vad.is_speech(pcm, self._sample_rate))


class FasterWhisperRecognizer:
    """Model yalnız yerel dosyalardan açılır; inference thread'i tekilleştirilir."""

    def __init__(self, config: VoiceConfig) -> None:
        if not config.stt_model:
            raise ValueError(
                "voice.stt_model için önceden indirilmiş faster-whisper modeli gerekli."
            )
        self.config = config
        self._model: Any = None
        self._load_lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self._final_waiting = threading.Event()
        self._cuda_handles: list[Any] = []

    def _prepare_cuda_libraries(self) -> None:
        if os.name != "nt" or self.config.stt_device != "cuda":
            return
        import ctypes

        for directory in self.config.cuda_library_dirs:
            if not directory.is_dir():
                raise RuntimeError("Yapılandırılmış CUDA kütüphane dizini bulunamadı")
            handle = os.add_dll_directory(str(directory))  # type: ignore[attr-defined, unused-ignore]
            self._cuda_handles.append(handle)
        for filename in ("cublasLt64_12.dll", "cublas64_12.dll", "cudnn64_9.dll"):
            for directory in self.config.cuda_library_dirs:
                path = directory / filename
                if path.is_file():
                    self._cuda_handles.append(ctypes.CDLL(str(path)))
                    break

    def _load(self) -> Any:
        if self._model is None:
            with self._load_lock:
                if self._model is None:
                    self._prepare_cuda_libraries()
                    try:
                        whisper_module = importlib.import_module("faster_whisper")
                    except ImportError as error:
                        raise RuntimeError(
                            "faster-whisper kurulu değil; `pip install .[voice]`."
                        ) from error
                    self._model = whisper_module.WhisperModel(
                        str(self.config.stt_model),
                        device=self.config.stt_device,
                        compute_type=self.config.stt_compute_type,
                        local_files_only=True,
                    )
        return self._model

    def prepare(self) -> None:
        """Ses aygıtı açılmadan önce yerel modeli doğrular; indirme yapmaz."""
        self._load()

    def unload(self) -> None:
        """Modeli bırakır (GPU belleği); sonraki çağrı yeniden yükler. Süren çıkarımı bekler."""
        # Önce çıkarım kilidi: çözüm sürerken model altından çekilmez. Sonra yükleme kilidi:
        # eşzamanlı bir _load yarım kalmış modeli yeniden atamasın.
        with self._inference_lock, self._load_lock:
            self._model = None
        # CTranslate2 belleği nesne toplanınca bırakılır; döngüsel referans beklemesin.
        gc.collect()

    async def transcribe(self, pcm: bytes) -> str:
        self._final_waiting.set()
        try:
            return await self._decode(pcm, partial=False)
        finally:
            self._final_waiting.clear()

    async def transcribe_partial(self, pcm: bytes) -> str:
        """Artan geçici pencereyi çözer; VoiceController sonucu asla dispatch etmez."""
        return await self._decode(pcm, partial=True)

    async def _decode(self, pcm: bytes, *, partial: bool) -> str:
        try:
            numpy = importlib.import_module("numpy")
        except ImportError as error:
            raise RuntimeError("Ses için `pip install .[voice]` kurulumu gerekli.") from error

        samples = numpy.frombuffer(pcm, dtype=numpy.int16).astype(numpy.float32) / 32768.0

        def infer() -> str:
            # asyncio iptali yerel inference thread'ini durduramaz.
            with self._inference_lock:
                if partial and self._final_waiting.is_set():
                    return ""
                model = self._load()
                language = (
                    None
                    if self.config.stt_language == "auto"
                    else ("en" if self.config.stt_language == "en" else "tr")
                )
                if self.config.stt_language == "tr_en":
                    # Kısa Türkçe komutta tüm diller arasında yanlış tahmin yapma.
                    # İngilizceye yalnız güçlü ses kanıtı olduğunda geçilir.
                    detected, confidence, probabilities = model.detect_language(audio=samples)
                    scores = dict(probabilities)
                    if detected == "en" and confidence >= 0.7 and (
                        scores.get("en", 0.0) >= 2 * scores.get("tr", 0.0)
                    ):
                        language = "en"
                segments, _info = model.transcribe(
                    samples,
                    language=language,
                    task="transcribe",
                    beam_size=(
                        self.config.stt_partial_beam_size
                        if partial
                        else self.config.stt_beam_size
                    ),
                    temperature=0,
                    hotwords=" ".join(self.config.stt_hotwords) or None,
                    vad_filter=self.config.stt_vad_filter,
                    vad_parameters={"min_speech_duration_ms": 100, "speech_pad_ms": 200},
                    condition_on_previous_text=False,
                )
                decoded = list(segments)
                if any(getattr(segment, "compression_ratio", 0.0) > 2.4 for segment in decoded):
                    return ""
                text = " ".join(
                    segment.text.strip() for segment in decoded
                    if getattr(segment, "avg_logprob", 0.0) >= self.config.stt_min_logprob
                    and getattr(segment, "no_speech_prob", 0.0) <= self.config.stt_max_no_speech
                ).strip()
                if self.config.stt_language == "tr_en" and any(
                    "CYRILLIC" in unicodedata.name(char, "") for char in text
                ):
                    return ""
                return "" if is_ghost_transcript(text) or is_repeating_transcript(text) else text

        return await asyncio.to_thread(infer)


CLOUD_STT_TIMEOUT_SECONDS = 8.0


class OpenAICompatibleTranscriber:
    """Karma tanıma (ADR 0079): komut sesini buluttaki uca gönderir, metni döndürür.

    Sınıf adı geçmişten kaldı. `stt_cloud_protocol: openai` OpenAI uyumlu
    `/audio/transcriptions` ucunu kullanır; `xai` xAI'nin uyumsuz `/stt` ucunu kullanır
    (model alanı yok, `file` son alan; ADR 0050). Hayalet/tekrar süzgeci ortaktır.

    Yalnız VoiceController'ın "komut olacak" dediği sözde çağrılır. Hata metnine URL, yanıt
    gövdesi veya anahtar konmaz; istisna zinciri de taşınmaz (sır sızdırmasın). Yönlendirme
    takip edilmez: yönlendirme anahtarı başka sunucuya taşıyabilirdi.
    """

    def __init__(
        self, config: VoiceConfig, endpoint_id: str, endpoint: EndpointConfig, audit: AuditLog,
        content_kind: str = "command_audio",
    ) -> None:
        self.config = config
        self.endpoint_id = endpoint_id
        self.endpoint = endpoint
        self.audit = audit
        # Denetim kaydı buluta ne gittiğini doğru söylemeli: dikte komut sesi değildir (ADR 0057).
        self.content_kind = content_kind

    @staticmethod
    def _wav(pcm: bytes, sample_rate: int) -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(pcm)
        return buffer.getvalue()

    async def transcribe(self, pcm: bytes) -> str:
        headers: dict[str, str] = {}
        if self.endpoint.api_key:
            key = stored_endpoint_key(self.endpoint_id)
            if not key:
                raise RuntimeError("Bulut tanıma için API anahtarı kayıtlı değil.")
            headers["Authorization"] = f"Bearer {key}"
        xai = self.config.stt_cloud_protocol == "xai"
        data = {} if xai else {"model": self.config.stt_cloud_model, "response_format": "json"}
        if self.config.stt_language in ("tr", "en"):
            data["language"] = self.config.stt_language
        path = "/stt" if xai else "/audio/transcriptions"
        # prompt yok: Whisper gürültüde prompt metnini yankılıyor (ADR 0079 eki).
        # Gizlilik denetimi sesi göndermeden önce yazılır; ses ve metin kaydedilmez.
        self.audit.emit(
            "cloud_stt_transfer", service=self.endpoint_id, content_kind=self.content_kind,
            allowed=True,
        )
        files = {"file": ("command.wav", self._wav(pcm, self.config.sample_rate), "audio/wav")}
        failed = False
        response: httpx.Response | None = None
        try:
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=CLOUD_STT_TIMEOUT_SECONDS
            ) as client:
                response = await client.post(
                    f"{self.endpoint.base_url}{path}",
                    data=data, files=files, headers=headers,
                )
        except httpx.HTTPError:
            failed = True
        if failed or response is None:
            raise RuntimeError("Bulut tanıma uca ulaşamadı veya süre doldu.")
        if response.status_code != 200:
            raise RuntimeError(f"Bulut tanıma başarısız (HTTP {response.status_code}).")
        try:
            text = response.json().get("text")
        except (ValueError, AttributeError):
            text = None
        if not isinstance(text, str):
            raise RuntimeError("Bulut tanıma yanıtı geçersiz.")
        text = text.strip()
        return "" if is_ghost_transcript(text) or is_repeating_transcript(text) else text

    async def transcribe_partial(self, pcm: bytes) -> str:
        # Kısmi çözümler buluta gitmez; denetleyici bu yolu çağırmaz, protokol için vardır.
        raise RuntimeError("Kısmi tanıma buluta gönderilmez.")


class SoundDeviceSink:
    """PCM'i küçük bloklarla yazıp ilk gerçek sink yazımında işaret üretir."""

    def __init__(
        self,
        echo_reference: EchoReferenceSink | None = None,
        on_echo_failure: Callable[[], None] | None = None,
    ) -> None:
        self._streams: set[Any] = set()
        self._audio_errors: tuple[type[Exception], ...] = ()
        self._echo_reference = echo_reference
        self._on_echo_failure = on_echo_failure
        # Son açılan çıkış akışının PortAudio'nun bildirdiği değerleri (ölçüm raporu için).
        # Bildirilen gecikme sürücü tahminidir; fiziksel duyulabilirlik ölçümü değildir.
        self.output_info: dict[str, float | int | None] | None = None

    def _record_output_info(self, stream: Any) -> None:
        def number(value: object) -> float | None:
            if isinstance(value, bool) or not isinstance(value, int | float):
                return None
            return float(value) if math.isfinite(value) else None

        device = getattr(stream, "device", None)
        self.output_info = {
            "latency_seconds": number(getattr(stream, "latency", None)),
            "sample_rate": number(getattr(stream, "samplerate", None)),
            "device": device if isinstance(device, int) and not isinstance(device, bool) else None,
        }

    def _feed_echo_reference(
        self,
        pcm: bytes,
        sample_rate: int,
        channels: int,
        sample_width: int,
    ) -> None:
        reference = self._echo_reference
        if reference is None:
            return
        try:
            reference.feed(pcm, sample_rate, channels, sample_width)
        except (ImportError, ValueError, RuntimeError, OSError) as error:
            self._echo_reference = None
            logger.warning(
                "Yankı referansı beslenemedi (%s); ses çıkışı sürüyor ve "
                "yankı referansı kapatıldı.",
                type(error).__name__,
            )
            if self._on_echo_failure is not None:
                self._on_echo_failure()

    async def play(
        self,
        chunks: AsyncIterator[PCMChunk],
        cancelled: asyncio.Event,
        on_first_pcm: Callable[[], None],
    ) -> None:
        try:
            sounddevice = importlib.import_module("sounddevice")
        except ImportError as error:
            raise RuntimeError("Ses için `pip install .[voice]` kurulumu gerekli.") from error
        audio_errors = _audio_exception_types(sounddevice)
        cleanup_errors = audio_errors + (OSError, RuntimeError)
        self._audio_errors = audio_errors
        stream: Any = None
        stream_format: tuple[int, int, int] | None = None
        notified = False
        failed = False
        try:
            async for chunk in chunks:
                if cancelled.is_set():
                    return
                if not chunk.pcm:
                    continue
                if (
                    chunk.sample_rate <= 0
                    or chunk.channels <= 0
                    or chunk.sample_width not in {1, 2, 4}
                ):
                    raise ValueError("PCM akış biçimi desteklenmiyor.")
                chunk_format = (chunk.sample_rate, chunk.channels, chunk.sample_width)
                if stream is not None and chunk_format != stream_format:
                    # Cümle cümle sentezde yedek TTS (ör. Edge -> Piper) farklı hızla
                    # gelebilir; eski akışla çalmak sesi yanlış perdeden çalardı (ADR 0043).
                    self._streams.discard(stream)
                    try:
                        await asyncio.to_thread(stream.stop)
                        await asyncio.to_thread(stream.close)
                    except cleanup_errors as error:
                        logger.warning("Ses çıkışı kapatılamadı (%s).", type(error).__name__)
                    stream = None
                if stream is None:
                    stream_format = chunk_format
                    stream = sounddevice.RawOutputStream(
                        samplerate=chunk.sample_rate,
                        channels=chunk.channels,
                        dtype={1: "int8", 2: "int16", 4: "int32"}.get(chunk.sample_width, "int16"),
                    )
                    stream.start()
                    self._streams.add(stream)
                    self._record_output_info(stream)
                sample_frame = chunk.channels * chunk.sample_width
                block_bytes = max(sample_frame, chunk.sample_rate * sample_frame // 50)
                block_bytes -= block_bytes % sample_frame
                if len(chunk.pcm) % sample_frame:
                    raise ValueError("PCM bloğu eksik örnek içeriyor.")
                for offset in range(0, len(chunk.pcm), block_bytes):
                    if cancelled.is_set():
                        return
                    block = chunk.pcm[offset : offset + block_bytes]
                    write_task = asyncio.create_task(asyncio.to_thread(stream.write, block))
                    try:
                        await asyncio.shield(write_task)
                    except asyncio.CancelledError:
                        # Yerel blocking write 20 ms ile sınırlıdır; stream'i ancak
                        # iptal et, sonra yazıcı thread'in çıktığını doğrula.
                        cancelled.set()
                        try:
                            await asyncio.to_thread(stream.abort)
                        except cleanup_errors as error:
                            logger.warning("Ses çıkışı iptal edilemedi (%s).", type(error).__name__)
                        await asyncio.shield(write_task)
                        raise
                    self._feed_echo_reference(
                        block,
                        chunk.sample_rate,
                        chunk.channels,
                        chunk.sample_width,
                    )
                    if not notified and block:
                        notified = True
                        on_first_pcm()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        except audio_errors as error:
            failed = True
            raise RuntimeError("Ses çıkış aygıtı başarısız oldu.") from error
        except (OSError, RuntimeError, ValueError):
            failed = True
            raise
        finally:
            # Önce aygıtı sustur; üretici thread/uzak akış temizliği bekletebilir.
            aborted = stream is not None and (cancelled.is_set() or failed)
            if aborted:
                try:
                    await asyncio.to_thread(stream.abort)
                except cleanup_errors as error:
                    logger.warning("Ses çıkışı iptal edilemedi (%s).", type(error).__name__)
            close_chunks = getattr(chunks, "aclose", None)
            if callable(close_chunks):
                try:
                    await close_chunks()
                except cleanup_errors as error:
                    logger.warning("TTS akışı kapatılamadı (%s).", type(error).__name__)
            if stream is not None:
                self._streams.discard(stream)
                try:
                    if not aborted:
                        await asyncio.to_thread(stream.stop)
                except cleanup_errors as error:
                    logger.warning("Ses çıkışı kapatılamadı (%s).", type(error).__name__)
                try:
                    await asyncio.to_thread(stream.close)
                except cleanup_errors as error:
                    logger.warning("Ses çıkışı kapatılamadı (%s).", type(error).__name__)

    async def close(self) -> None:
        streams, self._streams = tuple(self._streams), set()
        cleanup_errors = self._audio_errors + (OSError, RuntimeError)
        for stream in streams:
            try:
                await asyncio.to_thread(stream.abort)
            except cleanup_errors as error:
                logger.warning("Ses çıkışı iptal edilemedi (%s).", type(error).__name__)
            try:
                await asyncio.to_thread(stream.close)
            except cleanup_errors as error:
                logger.warning("Ses çıkışı kapatılamadı (%s).", type(error).__name__)


class PiperSynthesizer:
    """Piper modeli kullanıcı dosyasından yükler ve cümle PCM blokları üretir."""

    def __init__(self, config: VoiceConfig) -> None:
        if not config.piper_model:
            raise ValueError("voice.piper_model için önceden hazırlanmış Piper modeli gerekli.")
        self.config = config
        self._voice: Any = None
        self._inference_lock = threading.Lock()

    def _load(self) -> Any:
        if self._voice is None:
            try:
                piper_module = importlib.import_module("piper")
            except ImportError as error:
                raise RuntimeError("Piper TTS kurulu değil; `pip install .[voice]`.") from error
            config_path = self.config.piper_config
            self._voice = piper_module.PiperVoice.load(
                str(self.config.piper_model),
                config_path=config_path,
                use_cuda=False,
            )
        return self._voice

    def prepare(self) -> None:
        """Piper modelini ses aygıtı açılmadan doğrular."""
        self._load()

    async def stream(self, text: str, cancelled: asyncio.Event) -> AsyncIterator[PCMChunk]:
        chunks: queue.Queue[PCMChunk | None] = queue.Queue(maxsize=4)
        failure: list[BaseException] = []

        def produce() -> None:
            with self._inference_lock:
                try:
                    for audio in self._load().synthesize(text):
                        if cancelled.is_set():
                            break
                        pcm = audio.audio_int16_bytes
                        item = PCMChunk(
                            pcm,
                            audio.sample_rate,
                            audio.sample_channels,
                            audio.sample_width,
                        )
                        while not cancelled.is_set():
                            try:
                                chunks.put(item, timeout=0.1)
                                break
                            except queue.Full:
                                continue
                except (OSError, RuntimeError, ValueError) as error:
                    failure.append(error)
                finally:
                    with suppress(queue.Full):
                        chunks.put_nowait(None)

        worker = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while True:
                try:
                    item = await asyncio.to_thread(chunks.get, True, 0.1)
                except queue.Empty:
                    if worker.done():
                        break
                    if cancelled.is_set():
                        break
                    continue
                if item is None:
                    break
                if not cancelled.is_set():
                    yield item
            await asyncio.shield(worker)
            if failure:
                raise RuntimeError("Piper sesi üretilemedi.") from failure[0]
        finally:
            if not worker.done():
                # Generator kapanınca üreticiye iptal aktar; yerel native inference
                # bittiği ve thread lock bırakıldığı doğrulanana kadar bekle.
                cancelled.set()
                await asyncio.shield(worker)

    async def close(self) -> None:
        return None


EMA_NOT_INSTALLED_MSG = (
    "EMA ses motoru kurulu değil; Ayarlar > Ses > Modeller ve ölçüm'den indir."
)
_EMA_MAX_FRAME_BYTES = 16 * 1024 * 1024
_EMA_CLOSE_TIMEOUT_SECONDS = 2.0


def is_ema_available(addon_dir: Path | None = None) -> bool:
    """Süreç içi `ema_lightning` paketi veya kurulu EMA yan süreç yürütücüsü var mı."""
    return (
        importlib.util.find_spec("ema_lightning") is not None
        or ema_sidecar_executable(addon_dir).is_file()
    )


async def _read_exactly_or_cancel(
    reader: asyncio.StreamReader,
    n: int,
    cancelled: asyncio.Event,
) -> bytes | None:
    """Akıştan tam `n` bayt okur veya `cancelled` tetiklenirse `None` döner."""
    if cancelled.is_set():
        return None
    read_task = asyncio.create_task(reader.readexactly(n))
    cancel_task = asyncio.create_task(cancelled.wait())
    try:
        await asyncio.wait(
            {read_task, cancel_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        for task in (read_task, cancel_task):
            if not task.done():
                task.cancel()
        for task in (read_task, cancel_task):
            if task.cancelled():
                with suppress(asyncio.CancelledError):
                    await task
    if cancelled.is_set():
        if read_task.done() and not read_task.cancelled():
            with suppress(asyncio.IncompleteReadError):
                read_task.result()
        return None
    return read_task.result()


class EmaSynthesizer:
    """EMA Lightning ile yerel Türkçe PCM blokları üretir (süreç içi veya yan süreç)."""

    def __init__(
        self,
        config: VoiceConfig,
        *,
        sidecar_cmd: Sequence[str] | None = None,
        addon_dir: Path | None = None,
    ) -> None:
        self.config = config
        self._tts: Any = None
        self._inference_lock = threading.Lock()
        self._sidecar_cmd: tuple[str, ...] | None = (
            tuple(sidecar_cmd) if sidecar_cmd is not None else None
        )
        self._addon_dir = addon_dir
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._sidecar_errors: dict[int, str] = {}
        self._sidecar_lock = asyncio.Lock()
        self._req_id = 0

    def _load(self) -> Any:
        if self._tts is None:
            ema_module = importlib.import_module("ema_lightning")
            self._tts = ema_module.EMA()
        return self._tts

    def _resolve_sidecar_cmd(self) -> tuple[str, ...]:
        if self._sidecar_cmd is not None:
            return self._sidecar_cmd
        exe = ema_sidecar_executable(self._addon_dir)
        if exe.is_file():
            return (str(exe),)
        raise RuntimeError(EMA_NOT_INSTALLED_MSG)

    def prepare(self) -> None:
        """Süreç içi EMA varsa yükleyip ısınır; yan süreç ilk akışta tembel başlar."""
        if self._sidecar_cmd is not None:
            return
        try:
            self._load()
        except ImportError as error:
            if ema_sidecar_executable(self._addon_dir).is_file():
                return
            raise RuntimeError(EMA_NOT_INSTALLED_MSG) from error
        with self._inference_lock:
            self._tts.say(t("Merhaba."))

    async def stream(self, text: str, cancelled: asyncio.Event) -> AsyncIterator[PCMChunk]:
        if not text.strip():
            return
        if self._sidecar_cmd is None:
            try:
                self._load()
            except ImportError:
                cmd = self._resolve_sidecar_cmd()
            else:
                async for chunk in self._stream_in_process(text, cancelled):
                    yield chunk
                return
        else:
            cmd = self._sidecar_cmd
        async for chunk in self._stream_sidecar(cmd, text, cancelled):
            yield chunk

    async def _stream_in_process(
        self, text: str, cancelled: asyncio.Event
    ) -> AsyncIterator[PCMChunk]:
        chunks: queue.Queue[PCMChunk | None] = queue.Queue(maxsize=4)
        failure: list[BaseException] = []

        def produce() -> None:
            with self._inference_lock:
                try:
                    if cancelled.is_set():
                        return
                    numpy = importlib.import_module("numpy")
                    for chunk in self._load().stream(text, sample_rate=24000):
                        if cancelled.is_set():
                            break
                        x = numpy.clip(chunk, -1.0, 1.0)
                        pcm = (x * 32767).astype("<i2").tobytes()
                        item = PCMChunk(pcm, 24000, 1, 2)
                        while not cancelled.is_set():
                            try:
                                chunks.put(item, timeout=0.1)
                                break
                            except queue.Full:
                                continue
                except (OSError, RuntimeError, ValueError) as error:
                    failure.append(error)
                finally:
                    with suppress(queue.Full):
                        chunks.put_nowait(None)

        worker = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while True:
                try:
                    item = await asyncio.to_thread(chunks.get, True, 0.1)
                except queue.Empty:
                    if worker.done() or cancelled.is_set():
                        break
                    continue
                if item is None:
                    break
                if not cancelled.is_set():
                    yield item
            await asyncio.shield(worker)
            if failure:
                raise RuntimeError("EMA sesi üretilemedi.") from failure[0]
        finally:
            if not worker.done():
                # Generator kapanınca üreticiye iptal aktar; yerel inference
                # bittiği ve thread lock bırakıldığı doğrulanana kadar bekle.
                cancelled.set()
                await asyncio.shield(worker)

    async def _drain_stderr(self, stderr: asyncio.StreamReader) -> None:
        while True:
            try:
                raw = await stderr.readline()
            except (OSError, ValueError):
                return
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                logger.debug("EMA yan süreç stderr: %s", line)
                continue
            if (
                isinstance(parsed, dict)
                and isinstance(parsed.get("id"), int)
                and isinstance(parsed.get("error"), str)
            ):
                self._sidecar_errors[parsed["id"]] = parsed["error"]

    async def _ensure_sidecar(self, cmd: tuple[str, ...]) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        await self._kill_sidecar()
        self._sidecar_errors.clear()
        env = child_environment()
        if sys.platform == "win32":
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        if proc.stdin is None or proc.stdout is None or proc.stderr is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise RuntimeError("EMA ses motoru boruları açılamadı.")
        self._proc = proc
        self._stderr_task = asyncio.create_task(self._drain_stderr(proc.stderr))
        return proc

    async def _kill_sidecar(self) -> None:
        proc, self._proc = self._proc, None
        stderr_task, self._stderr_task = self._stderr_task, None
        if proc is not None:
            if proc.stdin is not None:
                with suppress(BrokenPipeError, ConnectionResetError, OSError):
                    proc.stdin.close()
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                with suppress(TimeoutError, OSError):
                    await asyncio.wait_for(proc.wait(), 2.0)
        if stderr_task is not None:
            if not stderr_task.done():
                stderr_task.cancel()
            with suppress(asyncio.CancelledError, OSError):
                await stderr_task
        self._sidecar_errors.clear()

    async def _stream_sidecar(
        self,
        cmd: tuple[str, ...],
        text: str,
        cancelled: asyncio.Event,
    ) -> AsyncIterator[PCMChunk]:
        if cancelled.is_set():
            return
        async with self._sidecar_lock:
            if cancelled.is_set():
                return
            proc = await self._ensure_sidecar(cmd)
            assert proc.stdin is not None and proc.stdout is not None
            self._req_id += 1
            req_id = self._req_id
            self._sidecar_errors.pop(req_id, None)
            request_line = (
                json.dumps({"id": req_id, "text": text}, ensure_ascii=False) + "\n"
            ).encode("utf-8")
            completed = False
            try:
                try:
                    proc.stdin.write(request_line)
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError) as error:
                    await self._kill_sidecar()
                    raise RuntimeError("EMA ses motoru beklenmedik biçimde kapandı.") from error

                while not cancelled.is_set():
                    try:
                        header = await _read_exactly_or_cancel(proc.stdout, 4, cancelled)
                    except asyncio.IncompleteReadError as error:
                        await self._kill_sidecar()
                        raise RuntimeError(
                            "EMA ses motoru beklenmedik biçimde kapandı."
                        ) from error
                    if header is None:
                        await self._kill_sidecar()
                        return
                    (frame_len,) = struct.unpack("<I", header)
                    if frame_len == 0:
                        # Önceki stderr hata JSON satırı okuma görevinden işlensin diye kısa ver.
                        await asyncio.sleep(0.01)
                        err_name = self._sidecar_errors.pop(req_id, None)
                        completed = True
                        if err_name is not None:
                            raise RuntimeError(f"EMA sesi üretilemedi ({err_name}).")
                        break
                    if frame_len > _EMA_MAX_FRAME_BYTES or frame_len % 2 != 0:
                        await self._kill_sidecar()
                        raise RuntimeError("EMA ses motoru geçersiz kare üretti.")
                    try:
                        payload = await _read_exactly_or_cancel(
                            proc.stdout, frame_len, cancelled
                        )
                    except asyncio.IncompleteReadError as error:
                        await self._kill_sidecar()
                        raise RuntimeError(
                            "EMA ses motoru beklenmedik biçimde kapandı."
                        ) from error
                    if payload is None:
                        await self._kill_sidecar()
                        return
                    yield PCMChunk(payload, 24000, 1, 2)
                if cancelled.is_set() and not completed:
                    await self._kill_sidecar()
            finally:
                if not completed and self._proc is proc:
                    # İstek bitmeden çıkıldı (iptal veya erken durdurma): yan süreç yeniden kurulur.
                    await self._kill_sidecar()

    async def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if proc.returncode is None and proc.stdin is not None:
            with suppress(BrokenPipeError, ConnectionResetError, OSError):
                proc.stdin.write(b'{"cmd": "quit"}\n')
                await proc.stdin.drain()
                proc.stdin.close()
            with suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), _EMA_CLOSE_TIMEOUT_SECONDS)
        await self._kill_sidecar()


# Bellek sınırları: kaynak TLS üzerinden Microsoft Edge TTS; PyAV ise faster-whisper'ın da süreç
# içinde kullandığı aynı FFmpeg kitaplığı, bu yüzden süreç içi çözme kabul edildi. Yine de hatalı
# ya da kötü niyetli bir yanıt belleği şişirmesin diye hem MP3 hem PCM tamponu sınırlıdır.
_EDGE_MP3_MAX_BYTES = 8 * 1024 * 1024
_EDGE_PCM_MAX_BYTES = 24000 * 2 * 600  # 10 dakikalık 24 kHz mono s16


def _ffmpeg_available(ffmpeg_cmd: str) -> bool:
    """Yapılandırılmış ffmpeg yolunun dosya olarak veya PATH'te bulunduğunu doğrular."""
    cmd = ffmpeg_cmd.strip()
    if not cmd:
        return False
    if Path(cmd).is_file():
        return True
    return shutil.which(cmd) is not None


def _pyav_error_types() -> tuple[type[Exception], ...]:
    """PyAV içe aktarıldığında FFmpegError tabanını güvenli biçimde döndürür."""
    try:
        av = importlib.import_module("av")
    except ImportError:
        return ()
    candidates: list[type[Exception]] = []
    for obj in (av, getattr(av, "error", None)):
        err = getattr(obj, "FFmpegError", None)
        if isinstance(err, type) and issubclass(err, Exception) and err not in candidates:
            candidates.append(err)
    return tuple(candidates)


def _decode_mp3_with_pyav(mp3_bytes: bytes) -> bytes:
    """Edge MP3 baytlarını ffmpeg olmadan PyAV ile 24 kHz tek kanallı s16le PCM'e çözer."""
    try:
        av = importlib.import_module("av")
    except ImportError as error:
        raise RuntimeError("Edge sesi için ffmpeg ya da PyAV gerekli.") from error
    if not mp3_bytes:
        return b""
    pyav_errors = _pyav_error_types() + (OSError, ValueError, RuntimeError)
    pcm = bytearray()
    too_big = False
    try:
        with av.open(io.BytesIO(mp3_bytes), format="mp3") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
                if len(pcm) > _EDGE_PCM_MAX_BYTES:
                    too_big = True
                    break
            else:
                for resampled in resampler.resample(None):
                    pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
    except pyav_errors as error:
        raise RuntimeError("PyAV MP3 çözümleyemedi.") from error
    if too_big or len(pcm) > _EDGE_PCM_MAX_BYTES:
        raise RuntimeError("Edge sesi beklenenden büyük; durduruldu.")
    return bytes(pcm)


class EdgeTTSynthesizer:
    """Edge MP3 akışını ffmpeg ile, yoksa süreç içi PyAV ile PCM'e çevirir."""

    def __init__(
        self,
        config: VoiceConfig,
        audit: AuditLog,
        *,
        mp3_decoder: Callable[[bytes], bytes] | None = None,
    ) -> None:
        if not config.allow_cloud_tts_text:
            raise ValueError("Edge TTS için allow_cloud_tts_text açık olmalı.")
        if not config.edge_voice:
            raise ValueError("voice.edge_voice açıkça ayarlanmalı.")
        self.config = config
        self.audit = audit
        self._mp3_decoder = mp3_decoder
        self._process: asyncio.subprocess.Process | None = None

    async def stream(self, text: str, cancelled: asyncio.Event) -> AsyncIterator[PCMChunk]:
        try:
            edge_tts = importlib.import_module("edge_tts")
        except ImportError as error:
            raise RuntimeError("Edge TTS kurulu değil; `pip install .[voice]`.") from error
        edge_errors = _edge_exception_types(edge_tts)
        # Gizlilik denetimi metni göndermeden önce yazılır; ham metin kaydedilmez.
        self.audit.emit(
            "cloud_tts_transfer",
            service="edge_tts",
            content_kind="assistant_response_text",
            allowed=True,
        )
        try:
            communicate = edge_tts.Communicate(text, self.config.edge_voice)
        except edge_errors as error:
            raise RuntimeError("Edge TTS yanıt vermedi.") from error
        if not _ffmpeg_available(self.config.ffmpeg):
            async for chunk in self._stream_with_decoder(communicate, edge_errors, cancelled):
                yield chunk
            return
        process = await self._start_process()
        self._process = process
        if process.stdin is None or process.stdout is None:
            try:
                await self._stop(process)
            finally:
                self._process = None
            raise RuntimeError("ffmpeg pipe'ları açılamadı.")

        async def feed() -> None:
            assert process.stdin is not None
            try:
                async for packet in communicate.stream():
                    if cancelled.is_set():
                        break
                    if packet.get("type") == "audio":
                        process.stdin.write(packet["data"])
                        await process.stdin.drain()
            except edge_errors as error:
                raise RuntimeError("Edge TTS akışı başarısız oldu.") from error
            finally:
                try:
                    process.stdin.close()
                    close_wait = asyncio.create_task(process.stdin.wait_closed())
                    try:
                        # Windows pipe callback'i ortak Future'ı sonradan tamamlar;
                        # feed iptali bu Future'ı iptal edip InvalidStateError üretmemeli.
                        await asyncio.shield(close_wait)
                    except asyncio.CancelledError:
                        await self._stop(process)
                        with suppress(BrokenPipeError, ConnectionResetError, OSError):
                            await close_wait
                        raise
                except (BrokenPipeError, ConnectionResetError):
                    logger.debug("ffmpeg stdin kapanırken pipe zaten kapanmıştı.")
                except (OSError, RuntimeError) as error:
                    logger.warning("ffmpeg girdisi kapatılamadı (%s).", type(error).__name__)

        feeder = asyncio.create_task(feed())
        remainder = b""
        try:
            while not cancelled.is_set():
                pcm = await process.stdout.read(4096)
                if not pcm:
                    break
                pcm = remainder + pcm
                # 16-bit mono PCM 2 bayt/örnek ister; kalan tek baytı sonraki okumaya taşı.
                odd = len(pcm) & 1
                remainder = pcm[-1:] if odd else b""
                aligned = pcm[:-1] if odd else pcm
                if aligned:
                    yield PCMChunk(aligned, 24000, 1, 2)
            if remainder and not cancelled.is_set():
                logger.debug("Edge TTS akışında sonda 1 eksik PCM baytı atlandı.")
            await feeder
            if await process.wait() != 0 and not cancelled.is_set():
                raise RuntimeError("ffmpeg MP3 çözümleyemedi.")
        finally:
            if not feeder.done():
                feeder.cancel()
            try:
                await feeder
            except asyncio.CancelledError:
                pass
            except (OSError, RuntimeError) as error:
                logger.warning("Edge TTS akışı temizlenemedi (%s).", type(error).__name__)
            await self._stop(process)
            self._process = None

    async def _stream_with_decoder(
        self,
        communicate: Any,
        edge_errors: tuple[type[Exception], ...],
        cancelled: asyncio.Event,
    ) -> AsyncIterator[PCMChunk]:
        """ffmpeg yokken MP3 paketlerini toplayıp süreç içi çözücüyle 4096 B PCM üretir."""
        decoder = self._mp3_decoder
        if decoder is None:
            try:
                importlib.import_module("av")
            except ImportError as error:
                raise RuntimeError("Edge sesi için ffmpeg ya da PyAV gerekli.") from error
            decoder = _decode_mp3_with_pyav
        buf = bytearray()
        try:
            async for packet in communicate.stream():
                if cancelled.is_set():
                    return
                if packet.get("type") == "audio":
                    buf.extend(packet["data"])
                    if len(buf) > _EDGE_MP3_MAX_BYTES:
                        raise RuntimeError("Edge sesi beklenenden büyük; durduruldu.")
        except edge_errors as error:
            raise RuntimeError("Edge TTS akışı başarısız oldu.") from error
        if cancelled.is_set() or not buf:
            return
        pcm = await asyncio.to_thread(decoder, bytes(buf))
        if cancelled.is_set() or not pcm:
            return
        # Yarım örnek (tek bayt) oynatıcıyı bozar; hizalı bölümden dilimle.
        pcm = pcm[: len(pcm) - (len(pcm) & 1)]
        for offset in range(0, len(pcm), 4096):
            if cancelled.is_set():
                return
            chunk = pcm[offset : offset + 4096]
            if chunk:
                yield PCMChunk(chunk, 24000, 1, 2)

    async def _start_process(self) -> asyncio.subprocess.Process:
        async def create() -> asyncio.subprocess.Process:
            return await asyncio.create_subprocess_exec(
                self.config.ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "mp3",
                "-i",
                "pipe:0",
                "-f",
                "s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                "pipe:1",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=child_environment(),
                # pythonw altında konsol uygulaması her yanıtta pencere açmasın.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        start_task = asyncio.create_task(create())
        try:
            return await asyncio.shield(start_task)
        except asyncio.CancelledError:
            try:
                process = await asyncio.shield(start_task)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                raise
            await self._stop(process)
            raise

    async def _stop(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 0.5)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                try:
                    await asyncio.wait_for(process.wait(), 2.0)
                except TimeoutError as error:
                    raise RuntimeError("ffmpeg süreci zamanında kapanmadı.") from error
        # Proactor pipe'ları process.wait() dönüşünden sonra hâlâ açık olabilir.
        # Çıkışı tüketmek transport kapanışını event loop kapanmadan tamamlar.
        try:
            await asyncio.wait_for(process.communicate(), 2.0)
        except TimeoutError as error:
            raise RuntimeError("ffmpeg pipe temizliği zamanında tamamlanmadı.") from error

    async def close(self) -> None:
        if self._process is not None:
            await self._stop(self._process)
            self._process = None


class FallbackSynthesizer:
    """Edge/Bulut ilk PCM'den önce başarısızsa Piper'a düşer; yarım cümleyi yinelemez."""

    def __init__(
        self,
        primary: SpeechSynthesizer,
        local: SpeechSynthesizer,
        strip_tags: tuple[str, ...] = (),
    ) -> None:
        self.primary = primary
        self.local = local
        self.strip_tags = strip_tags

    async def stream(self, text: str, cancelled: asyncio.Event) -> AsyncIterator[PCMChunk]:
        first = True
        try:
            async for chunk in self.primary.stream(text, cancelled):
                if cancelled.is_set():
                    return
                first = False
                yield chunk
        except (OSError, RuntimeError, ValueError) as error:
            logger.warning("Birincil TTS başarısız (%s).", type(error).__name__)
            if not first or cancelled.is_set():
                raise
            local_text = strip_emotion_tags(text, self.strip_tags)
            async for chunk in self.local.stream(local_text, cancelled):
                if cancelled.is_set():
                    return
                yield chunk

    async def close(self) -> None:
        await self.primary.close()
        await self.local.close()
