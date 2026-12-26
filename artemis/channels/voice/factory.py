"""Ses denetleyicisini ortak runtime'dan kurar; masaüstü köprüsü bunu işçide çağırır."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AsyncExitStack, contextmanager, suppress
from pathlib import Path
from typing import Protocol

from artemis.brain.agent_loop import RunResult
from artemis.brain.emotion import emotion_tags_active
from artemis.channels.runtime import Runtime
from artemis.channels.voice.adapters import (
    EdgeTTSynthesizer,
    EmaSynthesizer,
    FallbackSynthesizer,
    FasterWhisperRecognizer,
    OpenAICompatibleTranscriber,
    PiperSynthesizer,
    SoundDeviceMicrophone,
    SoundDeviceSink,
    WebRTCVAD,
)
from artemis.channels.voice.cloud_tts import CloudSpeechSynthesizer
from artemis.channels.voice.core import (
    AudioSink,
    Microphone,
    SpeechRecognizer,
    SpeechSynthesizer,
    TurnDetector,
    VoiceActivityDetector,
    VoiceController,
)
from artemis.channels.voice.denoise import (
    MODEL_SR,
    NOISE_LEVEL_ATTEN_DB,
    DeepFilterNetDenoiser,
    DenoiseDependencyError,
    DenoisedMicrophone,
)
from artemis.channels.voice.echo import (
    EchoCancelledMicrophone,
    EchoCanceller,
    EchoReference,
)
from artemis.channels.voice.game_mode import (
    GameModeRecognizer,
    SwappableRecognizer,
    fullscreen_app_active,
    resolve_light_model,
    resolve_model_label,
)
from artemis.channels.voice.kws import WakeSpotter
from artemis.channels.voice.live_text import SherpaLiveTranscriber
from artemis.channels.voice.multimodal import (
    capture_active_screen_png,
    is_voice_screen_context_allowed,
)
from artemis.channels.voice.silero import SileroVAD
from artemis.channels.voice.smart_turn import SmartTurnDetector
from artemis.channels.voice.speaker import (
    SpeakerEmbedder,
    SpeakerPrint,
    SpeakerVerifier,
    speaker_print_path,
)
from artemis.channels.voice.telemetry import VoiceTimingEvent
from artemis.config.model_paths import DEFAULT_NOISE_MODEL_DIR
from artemis.config.settings import Settings, VoiceConfig, cloud_tts_model
from artemis.config.work_profile import (
    effective_settings_for_profile,
    is_game_profile,
    is_local_only_profile,
    should_mute_tts,
)
from artemis.tools.app_resolver import AliasStoreError, alias_store

logger = logging.getLogger(__name__)

VOICE_STAGE_ATTR = "_artemis_voice_stage"

# Her ses başlatma/oturum aşaması için güvenli, sabit Türkçe hata nedenleri (ham istisna yok).
VOICE_STAGE_MESSAGES: dict[str, str] = {
    "denoiser": "gürültü engelleme başlatılamadı",
    "microphone": "mikrofon açılamadı",
    "sink": "hoparlör çıkışı açılamadı",
    "stt_cloud": "bulut konuşma tanıma hazırlanamadı",
    "stt_whisper": "konuşma tanıma modeli yüklenemedi",
    "tts_ema": "EMA ses sentezi başlatılamadı",
    "tts_piper": "Piper ses sentezi başlatılamadı",
    "tts_edge": "Edge ses sentezi başlatılamadı",
    "tts_cloud": "bulut ses sentezi başlatılamadı",
    "live_transcript": "canlı yazı modeli yüklenemedi",
    "wake": "uyandırma algılayıcı hazırlanamadı",
    "speaker": "konuşmacı tanıma hazırlanamadı",
    "vad": "ses algılayıcı (VAD) başlatılamadı",
    "turn_detector": "konuşma sonu algılayıcı başlatılamadı",
    "voice_session": "ses oturumu durdu",
}


def tag_voice_stage(error: BaseException, stage: str) -> BaseException:
    """İstisnaya ilk başarısız ses aşaması kodunu ekler (üst katman üzerine yazmaz)."""
    if not getattr(error, VOICE_STAGE_ATTR, None):
        with suppress(AttributeError, TypeError):
            setattr(error, VOICE_STAGE_ATTR, stage)
    return error


def voice_stage_of(error: BaseException) -> str | None:
    """İstisnaya eklenmiş ses aşaması kodunu döndürür (yoksa None)."""
    stage = getattr(error, VOICE_STAGE_ATTR, None)
    return stage if isinstance(stage, str) and stage else None


@contextmanager
def _voice_stage(stage: str) -> Iterator[None]:
    """Bu bloktan çıkan istisnayı ilgili ses aşamasıyla etiketler."""
    try:
        yield
    except asyncio.CancelledError:
        raise
    except Exception as error:
        tag_voice_stage(error, stage)
        raise


def alias_hotword_config(settings: Settings) -> VoiceConfig:
    """``stt_alias_hotwords`` açıksa öğretilmiş takma adların hedef adlarını ipucuna ekler.

    Yalnız kullanıcının düzelterek öğrettiği uygulamalar eklenir, katalog değil: geniş
    hotword listesi doğruluğu ve uyandırmayı bozabilir (ADR 0044). Ekleme ayarın sınırlarını
    (100 sözcük, 2048 karakter) aşmaz; sığmayan ad atlanır. Takma ad dosyası okunamazsa ses
    yine açılır, ipucu eklenmez.
    """
    voice = settings.voice
    if not voice.stt_alias_hotwords or not settings.persist_memory:
        return voice
    try:
        aliases = alias_store(settings.state_dir).load()
    except AliasStoreError as error:
        logger.warning("Takma ad ipuçları eklenemedi: %s", error)
        return voice
    words = list(voice.stt_hotwords)
    for name in sorted(set(aliases.values())):
        if name not in settings.applications or name in words:
            continue
        if len(words) >= 100 or sum(map(len, words)) + len(name) > 2048:
            break
        words.append(name)
    return VoiceConfig.model_validate({**voice.model_dump(), "stt_hotwords": tuple(words)})


def _denoise_reason(error: Exception) -> str:
    """``kind:metin``; kind `deps` (paket eksik) ve `model` (dosya sorunu) farklı çözüm ister."""
    if isinstance(error, DenoiseDependencyError | ImportError):
        return "deps:onnxruntime veya numpy kurulu değil"
    if isinstance(error, OSError):
        return "model:model dosyaları bulunamadı veya okunamadı"
    if isinstance(error, ValueError):
        return "model:model dosyası sha256 doğrulamasından geçmedi"
    return "model:model yüklenemedi (dosya bozuk olabilir)"


def build_vad(voice: VoiceConfig, on_state: StateCallback) -> VoiceActivityDetector:
    """Silero kurulamazsa ses hattı WebRTC ile sürer; düşüş ``vad:webrtc`` ile görünür olur."""
    if voice.vad_backend != "webrtc":
        try:
            return SileroVAD(threshold=voice.vad_threshold)
        except (OSError, ValueError, RuntimeError, ImportError) as error:
            logger.warning("Silero VAD açılamadı, WebRTC VAD ile sürülüyor: %s", error)
            on_state("vad:webrtc")
    return WebRTCVAD(voice)


def build_turn_detector(voice: VoiceConfig, on_state: StateCallback) -> TurnDetector | None:
    """Smart Turn kurulamazsa ses hattı onsuz sürer; düşüş ``turn:off`` ile görünür olur."""
    if not voice.turn_detection:
        return None
    try:
        return SmartTurnDetector(threshold=voice.turn_threshold)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        logger.warning("Smart Turn açılamadı, yalnız sessizlikle sürülüyor: %s", error)
        on_state("turn:off")
        return None


def _live_reason(error: Exception) -> str:
    """``denoise`` ile aynı ``kind:metin`` kalıbı; deps ve model farklı çözüm ister."""
    if isinstance(error, ImportError) or (
        isinstance(error, RuntimeError) and "pip install" in str(error)
    ):
        return "deps:sherpa-onnx veya huggingface-hub kurulu değil"
    return "model:canlı yazı modeli indirilemedi veya yüklenemedi"


async def build_wake_spotter(voice: VoiceConfig, on_state: StateCallback) -> WakeSpotter | None:
    """KWS ön-kapısı (ADR 0069); kurulamazsa transkript uyandırmasıyla sürer, düşüş görünür olur."""
    if voice.wake_backend != "kws":
        return None
    if not (voice.live_transcript_model and voice.live_transcript_revision):
        on_state("wake:unavailable:model:live_transcript_model/revision boş")
        return None
    spotter = WakeSpotter(
        voice.live_transcript_model, voice.live_transcript_revision, voice.wake_word,
        threshold=voice.wake_kws_threshold,
    )
    try:
        await _prepare(spotter)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        logger.warning("Uyandırma ön-kapısı açılamadı, transkriptle sürülüyor: %s", error)
        on_state("wake:unavailable:" + _live_reason(error))
        return None
    return spotter


def _speaker_reason(error: Exception) -> str:
    """``denoise``/``live`` ile aynı ``kind:metin`` kalıbı; deps ve model farklı çözüm ister."""
    if isinstance(error, ImportError) or (
        isinstance(error, RuntimeError) and "pip install" in str(error)
    ):
        return "deps:sherpa-onnx veya huggingface-hub kurulu değil"
    if isinstance(error, RuntimeError) and "sha256" in str(error).lower():
        return "model:konuşmacı modeli sha256 doğrulamasından geçmedi"
    return "model:konuşmacı modeli indirilemedi veya yüklenemedi"


async def build_speaker_verifier(
    voice: VoiceConfig, state_dir: Path, on_state: StateCallback
) -> SpeakerVerifier | None:
    """Ses izi doğrulayıcı (ADR 0107); kurulamazsa ses onsuz sürer, düşüş görünür olur."""
    if not voice.speaker_print:
        return None
    speaker_print = SpeakerPrint(
        speaker_print_path(state_dir), threshold=voice.speaker_threshold
    )
    if speaker_print.corrupt:
        on_state("speaker:unavailable:corrupt:ses izi dosyası okunamadı, sıfırlanmalı")
        return None
    verifier = SpeakerVerifier(SpeakerEmbedder(), speaker_print)
    try:
        await _prepare(verifier)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        logger.warning("Ses izi açılamadı, onsuz sürülüyor: %s", error)
        on_state("speaker:unavailable:" + _speaker_reason(error))
        return None
    return verifier


RunCommand = Callable[[str], Awaitable[RunResult]]
StateCallback = Callable[[str], None]


def _cloud_stt_ready(runtime: Runtime) -> bool:
    settings = runtime.settings
    endpoint_id = settings.voice.stt_cloud_endpoint
    return bool(
        endpoint_id
        and endpoint_id in settings.endpoints
        and (
            settings.voice.stt_cloud_protocol == "xai"
            or bool(settings.voice.stt_cloud_model.strip())
        )
    )


def _live_settings(runtime: Runtime) -> Settings:
    context = getattr(runtime, "context", None)
    live_settings = getattr(context, "settings", None)
    return live_settings if isinstance(live_settings, Settings) else runtime.settings


def _live_profile(runtime: Runtime) -> str:
    return str(getattr(_live_settings(runtime), "work_profile", "work"))


def _direct_audio_voice(
    runtime: Runtime, voice: VoiceConfig, on_state: StateCallback
) -> tuple[VoiceConfig, bool]:
    """Komutu beyin modeli sesten anlıyorsa yerelde yalnız uyandırma kalır; hafif model yeter.

    İkinci değer: beyin sesi duymuyor, komut yazıdan anlaşılacak (seçili tanıma yolu sürer).
    """
    if not voice.direct_audio_input:
        return voice, False
    settings = effective_settings_for_profile(_live_settings(runtime))
    if not settings.voice.direct_audio_input:  # gizli profil sesi dışarı göndermez
        return voice, False
    for name in filter(None, (settings.primary_model, settings.hard_model)):
        model = settings.models.get(name)
        if model is None or not model.hears_audio:
            on_state(f"direct:deaf:{name}")
            return voice, True
    light_path = resolve_light_model(voice)
    if light_path is None:
        on_state("direct:no_light")
        return voice, False
    return voice.model_copy(update={"stt_model": light_path}), False


def _setup_game_mode(
    runtime: Runtime,
    whisper: FasterWhisperRecognizer,
    local_voice: VoiceConfig,
    cloud_recognizer: OpenAICompatibleTranscriber | None,
    on_state: StateCallback,
    cleanup: AsyncExitStack,
) -> tuple[SpeechRecognizer, OpenAICompatibleTranscriber | None, Callable[[], bool] | None]:
    """Oyun modu açıkken veya Oyun profilinde ana modeli hafif veya bulut hedefe geçirir."""
    settings = runtime.settings
    profile = _live_profile(runtime)
    if not settings.voice.game_mode and not is_game_profile(profile):
        return whisper, cloud_recognizer, None
    detector: Callable[[], bool] = lambda: (  # noqa: E731
        fullscreen_app_active() or is_game_profile(_live_profile(runtime))
    )
    primary_label = resolve_model_label(local_voice.stt_model, "ana yerel model")
    light_path = resolve_light_model(settings.voice)
    if settings.voice.game_mode_target == "cloud" and not is_local_only_profile(profile):
        if not _cloud_stt_ready(runtime):
            on_state("game:cloud_unavailable")
            return whisper, cloud_recognizer, None
        if light_path is None:
            # Uyandırma yerelde verilmeli: hafif model yokken bulut hedefi her sesi buluta
            # yollardı ("Artemis"ten öncesi dahil). Büyük model GPU'da kalır.
            on_state("game:unavailable")
            return whisper, cloud_recognizer, None
        endpoint_id = settings.voice.stt_cloud_endpoint
        with _voice_stage("stt_cloud"):
            active_cloud = cloud_recognizer or OpenAICompatibleTranscriber(
                local_voice, endpoint_id, settings.endpoints[endpoint_id], runtime.audit,
            )
        cloud_name = settings.voice.stt_cloud_model.strip() or endpoint_id
        should_use_cloud: Callable[[], bool] | None = None
        with _voice_stage("stt_whisper"):
            wake_cfg = VoiceConfig.model_validate({
                **local_voice.model_dump(),
                "stt_model": light_path,
                "stt_device": "cpu",
                "stt_compute_type": "int8",
                "stt_hotwords": (local_voice.wake_word,),
            })
            light_rec: SwappableRecognizer = FasterWhisperRecognizer(wake_cfg)
            wake_name = resolve_model_label(light_path, "small")
            light_label = f"{wake_name} (CPU) + Bulut ({cloud_name})"
            game = GameModeRecognizer(
                whisper, light_rec, detector, on_state,
                primary_label=primary_label, light_label=light_label,
            )
            if settings.voice.stt_mode != "hybrid":
                should_use_cloud = lambda: (  # noqa: E731
                    game.in_game and not is_local_only_profile(_live_profile(runtime))
                )
            game.start()
        cleanup.callback(game.close)
        return game, active_cloud, should_use_cloud
    if light_path is None:
        # Hafif model yoksa büyük model GPU'da kalır; durum görünür olur.
        on_state("game:unavailable")
        return whisper, cloud_recognizer, None
    if light_path == local_voice.stt_model:  # zaten hafif model dinliyor
        return whisper, cloud_recognizer, None
    with _voice_stage("stt_whisper"):
        light = FasterWhisperRecognizer(local_voice.model_copy(update={"stt_model": light_path}))
        game = GameModeRecognizer(
            whisper, light, detector, on_state,
            primary_label=primary_label, light_label=resolve_model_label(light_path, "small"),
        )
        game.start()
    # Kurulum yarıda kalırsa izleyici iş parçacığı da durur.
    cleanup.callback(game.close)
    return game, cloud_recognizer, None


async def _build_denoiser(
    voice: VoiceConfig, on_state: StateCallback
) -> DeepFilterNetDenoiser | None:
    if not voice.noise_suppression:
        return None
    # Gürültü engelleme isteğe bağlı bir iyileştirmedir: kurulamazsa ses hattı ham
    # mikrofonla sürer, ama durum görünür olur (sessizce çalışıyormuş gibi davranılmaz).
    try:
        model_dir = voice.noise_model_dir or DEFAULT_NOISE_MODEL_DIR
        return await asyncio.to_thread(
            DeepFilterNetDenoiser,
            model_dir,
            atten_lim_db=NOISE_LEVEL_ATTEN_DB[voice.noise_suppression_level],
            frame_samples=voice.sample_rate * voice.frame_ms // 1000,
        )
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        logger.warning("Gürültü engelleme açılamadı, ham mikrofonla sürülüyor: %s", error)
        on_state("denoise:unavailable:" + _denoise_reason(error))
        return None


def _wrap_audio_io(
    voice: VoiceConfig,
    denoiser: DeepFilterNetDenoiser | None,
    microphone: Microphone | None,
    sink: AudioSink | None,
    on_state: StateCallback,
    cleanup: AsyncExitStack,
) -> tuple[Microphone, AudioSink]:
    with _voice_stage("microphone"):
        if microphone is None:
            microphone = SoundDeviceMicrophone(
                voice,
                device=voice.input_device,
                capture_rate=MODEL_SR if denoiser is not None else None,
            )
        cleanup.push_async_callback(_close_optional, microphone)
        echo_reference: EchoReference | None = None
        if voice.echo_cancellation:
            reference = EchoReference(MODEL_SR if denoiser is not None else voice.sample_rate)
            echo_reference = reference

            def make_canceller(rate: int) -> EchoCanceller:
                reference.retarget(rate)
                return EchoCanceller(rate, reference, delay_ms=voice.echo_delay_ms)

            echo_off_reported = False

            def report_echo_state(state: str) -> None:
                # Mikrofon sarmalayıcısı ve hoparlör beslemesi aynı arızayı ayrı ayrı görebilir
                # (ör. livekit yok); kullanıcıya tek bildirim yeter.
                nonlocal echo_off_reported
                if state == "echo:off":
                    if echo_off_reported:
                        return
                    echo_off_reported = True
                on_state(state)

            microphone = EchoCancelledMicrophone(microphone, make_canceller, report_echo_state)
        if denoiser is not None:
            microphone = DenoisedMicrophone(
                microphone, denoiser, on_state, raw_for_stt=not voice.noise_suppression_stt
            )
    with _voice_stage("sink"):
        if sink is None and echo_reference is None:
            sink = SoundDeviceSink()
        elif sink is None:
            sink = SoundDeviceSink(
                echo_reference=echo_reference,
                on_echo_failure=lambda: report_echo_state("echo:off"),
            )
        cleanup.push_async_callback(_close_optional, sink)
    return microphone, sink


async def _build_synthesizer(
    runtime: Runtime, cleanup: AsyncExitStack
) -> tuple[SpeechSynthesizer, PiperSynthesizer | None]:
    settings = runtime.settings
    synthesizer: SpeechSynthesizer
    local_tts: PiperSynthesizer | None = None
    if settings.voice.tts_backend == "edge":
        with _voice_stage("tts_edge"):
            edge_tts = EdgeTTSynthesizer(settings.voice, runtime.audit)
        cleanup.push_async_callback(_close_optional, edge_tts)
        # Gizli yanıtların buluta gitmemesi için piper_model varken yerel sentez hazırlanır.
        if settings.voice.piper_model:
            with _voice_stage("tts_piper"):
                local_tts = PiperSynthesizer(settings.voice)
                await _prepare(local_tts)
            cleanup.push_async_callback(_close_optional, local_tts)
        # Yedek yalnız Piper modeli varken kurulur: `tts_local_fallback` varsayılan açıktır ve
        # model yokken Piper kurucusu çalışabilecek Edge sesini de kapatırdı.
        if settings.voice.tts_local_fallback and local_tts is not None:
            synthesizer = FallbackSynthesizer(edge_tts, local_tts)
        else:
            synthesizer = edge_tts
    elif settings.voice.tts_backend == "ema":
        with _voice_stage("tts_ema"):
            primary_tts = EmaSynthesizer(settings.voice)
        has_piper_fallback = bool(settings.voice.tts_local_fallback and settings.voice.piper_model)
        try:
            with _voice_stage("tts_ema"):
                await _prepare(primary_tts)
        except RuntimeError as error:
            # EMA kaldırıldı/bozuk: yedek Piper varsa ses tamamen kapanmaz (K9-7).
            if not has_piper_fallback:
                raise
            logger.warning("EMA ses motoru hazırlanamadı, Piper'a geçiliyor: %s", error)
            with _voice_stage("tts_piper"):
                local_tts = PiperSynthesizer(settings.voice)
                await _prepare(local_tts)
            cleanup.push_async_callback(_close_optional, local_tts)
            return local_tts, local_tts
        cleanup.push_async_callback(_close_optional, primary_tts)
        primary_tts.keep_warm()
        if has_piper_fallback:
            with _voice_stage("tts_piper"):
                local_tts = PiperSynthesizer(settings.voice)
                await _prepare(local_tts)
            cleanup.push_async_callback(_close_optional, local_tts)
            synthesizer = FallbackSynthesizer(primary_tts, local_tts)
        else:
            synthesizer = primary_tts
    elif settings.voice.tts_backend == "cloud":
        with _voice_stage("tts_cloud"):
            endpoint_id = settings.voice.tts_cloud_endpoint
            saved = cloud_tts_model(settings)
            cloud_tts = CloudSpeechSynthesizer(
                settings.voice,
                endpoint_id,
                settings.endpoints[endpoint_id],
                runtime.audit,
                paid=None if saved is None else (
                    saved.input_per_million > 0 or saved.output_per_million > 0
                ),
            )
        cleanup.push_async_callback(_close_optional, cloud_tts)
        # Gizli yanıtların buluta gitmemesi için piper_model varken yerel sentez hazırlanır.
        if settings.voice.piper_model:
            with _voice_stage("tts_piper"):
                local_tts = PiperSynthesizer(settings.voice)
                await _prepare(local_tts)
            cleanup.push_async_callback(_close_optional, local_tts)
        # Ücretsiz model süresi dolduğunda veya kota sınırında yerel Piper'a düşülür.
        if settings.voice.tts_local_fallback and local_tts is not None:
            synthesizer = FallbackSynthesizer(
                cloud_tts, local_tts, strip_tags=emotion_tags_active(settings.voice)
            )
        else:
            synthesizer = cloud_tts
    else:
        with _voice_stage("tts_piper"):
            local_tts = PiperSynthesizer(settings.voice)
            await _prepare(local_tts)
        cleanup.push_async_callback(_close_optional, local_tts)
        synthesizer = local_tts
    return synthesizer, local_tts


async def _build_live_transcriber(
    voice: VoiceConfig, on_state: StateCallback
) -> SherpaLiveTranscriber | None:
    if not voice.live_transcript:
        return None
    # Canlı yazı yalnız gösterimdir (ADR 0047): kurulamazsa ses hattı onsuz sürer.
    if not (voice.live_transcript_model and voice.live_transcript_revision):
        on_state("live:unavailable:model:live_transcript_model/revision boş")
        return None
    candidate = SherpaLiveTranscriber(
        voice.live_transcript_model, voice.live_transcript_revision
    )
    try:
        await _prepare(candidate)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        logger.warning("Canlı yazı açılamadı, onsuz sürülüyor: %s", error)
        on_state("live:unavailable:" + _live_reason(error))
        return None
    return candidate


async def build_voice_controller(
    runtime: Runtime, run_command: RunCommand, on_state: StateCallback,
    *, on_timing: Callable[[str, float], None] | None = None,
    on_event: Callable[[VoiceTimingEvent], None] | None = None,
    microphone: Microphone | None = None,
    sink: AudioSink | None = None,
) -> VoiceController:
    """STT/TTS modellerini hazırlar; eksik model OSError/RuntimeError/ValueError olarak çıkar.

    ``microphone``/``sink`` yalnız ölçüm içindir (bench WAV mikrofonu, sessiz sink): verilirse
    ses aygıtı açılmaz; yankı/gürültü sarmalayıcıları ve STT/TTS/model hattı aynen kurulur.

    Hazırlık engelleyici dosya/model yüklemesi olduğu için ``to_thread`` ile yapılır:
    işçi döngüsü (onay iptali, kapanış) hazırlık sürerken tıkanmaz. Onay çağrısı
    burada bağlanmaz; onay yalnız ``create_runtime``'a verilen ekran onayıdır.
    """
    settings = runtime.settings
    with _voice_stage("denoiser"):
        denoiser = await _build_denoiser(settings.voice, on_state)
    # Gürültü engelleme açıksa mikrofon yerel 48 kHz yakalanır (modelin doğal hızı, >8 kHz bilgi
    # korunur); açılamazsa adaptör uyarıyla 16 kHz'e döner. Aşağı akış hep 16 kHz görür.
    async with AsyncExitStack() as cleanup:
        microphone, sink = _wrap_audio_io(
            settings.voice, denoiser, microphone, sink, on_state, cleanup
        )
        cloud_recognizer: OpenAICompatibleTranscriber | None = None
        if settings.voice.stt_mode == "hybrid":
            with _voice_stage("stt_cloud"):
                endpoint_id = settings.voice.stt_cloud_endpoint
                cloud_recognizer = OpenAICompatibleTranscriber(
                    alias_hotword_config(settings), endpoint_id,
                    settings.endpoints[endpoint_id], runtime.audit,
                )
        with _voice_stage("stt_whisper"):
            local_voice = alias_hotword_config(settings)
            # Gemini'de bilgisayar kipi ve yedek yerel metinle çalışır; adlar kalmalı (ADR 0109).
            gemini = settings.voice.stt_cloud_protocol == "gemini"
            if cloud_recognizer is not None and not gemini:
                # Hybrid'de yerel tanıyıcı yalnız uyandırmaya karar verir; tam hotword listesi
                # "Artemis tarayıcı" gibi kuyruk halüsinasyonu üretiyordu (ADR 0079 eki).
                local_voice = VoiceConfig.model_validate(
                    {**local_voice.model_dump(), "stt_hotwords": (local_voice.wake_word,)}
                )
            local_voice, brain_deaf = _direct_audio_voice(runtime, local_voice, on_state)
            whisper = FasterWhisperRecognizer(local_voice)
            await _prepare(whisper)
        recognizer, cloud_recognizer, should_use_cloud = _setup_game_mode(
            runtime, whisper, local_voice, cloud_recognizer, on_state, cleanup,
        )
        synthesizer, local_tts = await _build_synthesizer(runtime, cleanup)
        with _voice_stage("live_transcript"):
            live = await _build_live_transcriber(settings.voice, on_state)
        with _voice_stage("wake"):
            wake_spotter = await build_wake_spotter(settings.voice, on_state)
        if wake_spotter is not None:
            cleanup.callback(wake_spotter.close)
        speaker_verifier: SpeakerVerifier | None = None
        if settings.voice.speaker_print:
            with _voice_stage("speaker"):
                speaker_verifier = await build_speaker_verifier(
                    settings.voice, settings.state_dir, on_state
                )
        if speaker_verifier is not None:
            cleanup.callback(speaker_verifier.close)
        with _voice_stage("vad"):
            vad = build_vad(settings.voice, on_state)
        with _voice_stage("turn_detector"):
            turn_detector = build_turn_detector(settings.voice, on_state)
        def capture_screen() -> bytes | None:
            live_settings = _live_settings(runtime)
            if not is_voice_screen_context_allowed(live_settings):
                return None
            effective = effective_settings_for_profile(live_settings)
            return capture_active_screen_png(
                max_width=effective.computer_use.screenshot_width
            )

        controller = VoiceController(
            runtime.runner,
            settings.voice,
            microphone,
            vad,
            recognizer,
            synthesizer,
            sink,
            run_command=run_command,
            stream_responses=settings.voice.streaming,
            on_state=on_state,
            on_timing=on_timing,
            on_event=on_event,
            on_input_level=lambda level: on_state(f"level:{level}"),
            on_transcript=lambda text: on_state("heard:" + text[:200]),
            cloud_recognizer=cloud_recognizer,
            live_transcriber=live,
            on_live_text=lambda text: on_state("live:" + text[:200]),
            turn_detector=turn_detector,
            wake_spotter=wake_spotter,
            speaker_verifier=speaker_verifier,
            should_use_cloud=should_use_cloud,
            local_synthesizer=local_tts,
            audit=runtime.audit,
            muted=should_mute_tts(_live_profile(runtime)),
            profile_getter=lambda: _live_profile(runtime),
            capture_screen=capture_screen,
            brain_deaf=brain_deaf,
        )
        cleanup.pop_all()
        return controller


async def build_dictation_recognizer(
    runtime: Runtime, content_kind: str = "dictation_audio"
) -> SpeechRecognizer:
    """Dikte (ADR 0057) ses yoluyla AYNI gizlilik ayarını izler: `stt_mode: hybrid` seçilmişse
    ses bulut ucuna gider (`cloud_stt_transfer` denetimiyle), değilse yerel Whisper kullanılır.
    Yeni bir izin ya da atlama yolu yoktur. `content_kind` yalnız denetim etiketidir (Telegram
    sesi `telegram_audio`, ADR 0064). Hazırlık engelleyicidir, `to_thread` ile yapılır."""
    settings = runtime.settings
    profile = _live_profile(runtime)
    # Dikte (dictation_audio) komut yolu değildir: uygulama/komut hotword listesi sessizlikte
    # sahte uygulama adları uydurabildiği için yalnız yerel diktede temizlenir.
    voice = (
        settings.voice.model_copy(update={"stt_hotwords": ()})
        if content_kind == "dictation_audio"
        else alias_hotword_config(settings)
    )
    if settings.voice.stt_mode == "hybrid" and not is_local_only_profile(profile):
        endpoint_id = settings.voice.stt_cloud_endpoint
        return OpenAICompatibleTranscriber(
            voice, endpoint_id, settings.endpoints[endpoint_id], runtime.audit,
            content_kind=content_kind,
        )
    recognizer = FasterWhisperRecognizer(voice)
    await _prepare(recognizer)
    return recognizer


async def _close_optional(resource: object) -> None:
    closer = getattr(resource, "close", None)
    if closer is not None:
        try:
            # WakeSpotter/SherpaLiveTranscriber.close eşzamanlıdır; ötekiler eşzamansız.
            if inspect.isawaitable(result := closer()):
                await result
        except (OSError, RuntimeError, ValueError) as error:
            logger.warning("Ses kaynağı kapatılamadı (%s).", type(error).__name__)


class PreparedResource(Protocol):
    def prepare(self) -> None: ...


async def _prepare(resource: PreparedResource) -> None:
    """to_thread iptali yüklemeyi durdurmaz; bitince kapat, yarışarak dispose etme."""
    task = asyncio.create_task(asyncio.to_thread(resource.prepare))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        def finish_and_close(done: asyncio.Task[None]) -> None:
            if done.cancelled():
                # Döngü kapanıyorsa çalışan thread'e yarışarak dokunulmaz.
                return
            error = done.exception()
            if error is not None:
                logger.debug("İptal edilen hazırlık başarısız (%s).", type(error).__name__)
            asyncio.create_task(_close_optional(resource))

        task.add_done_callback(finish_and_close)
        raise
    except (OSError, RuntimeError, ValueError, ImportError):
        await _close_optional(resource)
        raise
