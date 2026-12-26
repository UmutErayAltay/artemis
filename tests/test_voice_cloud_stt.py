"""Karma tanıma (ADR 0079): bulut adaptörü, denetleyici kararı, ayar doğrulaması.

Ağ yalnız loopback sahte sunucudur; gerçek sır kullanılmaz.
"""

import base64
import io
import json
import wave
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from artemis.channels.voice import adapters, factory
from artemis.channels.voice.adapters import OpenAICompatibleTranscriber
from artemis.channels.voice.core import AudioSegment, VoiceController
from artemis.config.settings import EndpointConfig, Settings, VoiceConfig
from tests.test_voice_core import (
    FakeMic,
    FakeRecognizer,
    FakeRunner,
    FakeSink,
    FakeTTS,
    FakeVAD,
)


@dataclass
class Server:
    url: str = ""
    status: int = 200
    body: bytes = b'{"text": "bulut metni"}'
    headers: dict[str, str] = field(default_factory=dict)
    hold: bool = False
    release: Event = field(default_factory=Event)
    requests: list[tuple[str, dict[str, str], bytes]] = field(default_factory=list)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    state = Server()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            """Erişim günlüğü anahtar veya gövde yazmaz."""

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            state.requests.append(
                (self.path, dict(self.headers.items()), self.rfile.read(length))
            )
            if state.hold:
                state.release.wait(timeout=5)
                return
            self.send_response(state.status)
            self.send_header("Content-Length", str(len(state.body)))
            for key, value in state.headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(state.body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{httpd.server_port}/v1"
    thread = Thread(target=lambda: httpd.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield state
    finally:
        state.release.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


class Audit:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event: str, **fields: Any) -> None:
        self.records.append((event, fields))


def _transcriber(
    server: Server, *, api_key: bool = False, **voice: Any
) -> tuple[OpenAICompatibleTranscriber, Audit]:
    audit = Audit()
    config = VoiceConfig(
        stt_mode="hybrid", stt_cloud_endpoint="bulut", stt_cloud_model="whisper-x",
        **voice,
    )
    endpoint = EndpointConfig(base_url=server.url, api_key=api_key)
    return OpenAICompatibleTranscriber(config, "bulut", endpoint, audit), audit  # type: ignore[arg-type]


async def test_request_shape_without_key(server: Server) -> None:
    transcriber, audit = _transcriber(server, stt_hotwords=("Artemis", "Brave"))
    assert await transcriber.transcribe(b"\x01\x00" * 160) == "bulut metni"
    path, headers, body = server.requests[0]
    assert path == "/v1/audio/transcriptions"
    assert not any(key.lower() == "authorization" for key in headers)
    assert headers["Content-Type"].startswith("multipart/form-data")
    for fragment in (
        b'name="model"\r\n\r\nwhisper-x', b'name="language"\r\n\r\ntr',
        b'name="response_format"\r\n\r\njson',
        b'name="file"; filename="command.wav"', b"RIFF",
    ):
        assert fragment in body, fragment
    # Hotword'den prompt kurulmaz: Whisper gürültüde prompt'u yankılıyor.
    assert b'name="prompt"' not in body
    # Denetim kaydı ses ya da metin taşımaz.
    assert audit.records == [
        ("cloud_stt_transfer",
         {"service": "bulut", "content_kind": "command_audio", "allowed": True})
    ]


async def test_wav_is_16k_mono_int16_and_language_omitted_unless_tr(server: Server) -> None:
    transcriber, _ = _transcriber(server, stt_language="auto")
    pcm = b"\x01\x00" * 160
    await transcriber.transcribe(pcm)
    body = server.requests[0][2]
    assert b'name="language"' not in body and b'name="prompt"' not in body
    wav_bytes = body[body.index(b"RIFF"):]
    with wave.open(io.BytesIO(wav_bytes[: 44 + len(pcm)])) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert wav.readframes(160) == pcm


async def test_key_sent_as_bearer_only_when_endpoint_needs_it(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapters, "stored_endpoint_key", lambda endpoint_id: "gizli-test")
    transcriber, _ = _transcriber(server, api_key=True)
    await transcriber.transcribe(b"\x00\x00")
    assert server.requests[0][1]["Authorization"] == "Bearer gizli-test"


async def test_missing_key_raises_without_sending(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapters, "stored_endpoint_key", lambda endpoint_id: None)
    transcriber, _ = _transcriber(server, api_key=True)
    with pytest.raises(RuntimeError):
        await transcriber.transcribe(b"\x00\x00")
    assert server.requests == []


async def test_redirect_is_not_followed(server: Server) -> None:
    server.status = 307
    server.headers = {"Location": server.url + "/baska"}
    transcriber, _ = _transcriber(server)
    with pytest.raises(RuntimeError, match="307"):
        await transcriber.transcribe(b"\x00\x00")
    assert len(server.requests) == 1


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_http_error_raises_without_body_or_key(
    server: Server, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapters, "stored_endpoint_key", lambda endpoint_id: "gizli-test")
    server.status = status
    server.body = b'{"error": "yanit-govdesi-sizmasin"}'
    transcriber, _ = _transcriber(server, api_key=True)
    with pytest.raises(RuntimeError) as caught:
        await transcriber.transcribe(b"\x00\x00")
    message = str(caught.value)
    assert str(status) in message and "gizli-test" not in message
    assert "sizmasin" not in message and server.url not in message


@pytest.mark.parametrize("body", [b"html", b"[]", b'{"text": 5}', b"{}"])
async def test_malformed_json_raises(server: Server, body: bytes) -> None:
    server.body = body
    transcriber, _ = _transcriber(server)
    with pytest.raises(RuntimeError):
        await transcriber.transcribe(b"\x00\x00")


async def test_timeout_raises(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapters, "CLOUD_STT_TIMEOUT_SECONDS", 0.3)
    server.hold = True
    transcriber, _ = _transcriber(server)
    with pytest.raises(RuntimeError):
        await transcriber.transcribe(b"\x00\x00")


async def test_ghost_cloud_text_is_dropped(server: Server) -> None:
    server.body = '{"text": "Abone olmayı unutmayın"}'.encode()
    transcriber, _ = _transcriber(server)
    assert await transcriber.transcribe(b"\x00\x00") == ""


def test_legacy_consent_key_is_ignored_but_other_extras_rejected() -> None:
    assert VoiceConfig.model_validate({"allow_cloud_stt_audio": True}).stt_mode == "local"
    with pytest.raises(ValidationError):
        VoiceConfig.model_validate({"bilinmeyen_anahtar": 1})


# ---- Denetleyici ----


class CloudFake:
    def __init__(self, text: str | Exception) -> None:
        self.text = text
        self.calls = 0

    async def transcribe(self, _pcm: bytes) -> str:
        self.calls += 1
        if isinstance(self.text, Exception):
            raise self.text
        return self.text

    async def transcribe_partial(self, _pcm: bytes) -> str:
        raise AssertionError("kısmi çözüm buluta gitmemeli")


def _controller(local: list[str], cloud: CloudFake, **config: Any):  # type: ignore[no-untyped-def]
    runner, events = FakeRunner(), []
    recognizer = FakeRecognizer(local)
    controller = VoiceController(
        runner, VoiceConfig(**config), FakeMic(), FakeVAD([]), recognizer, FakeTTS(),
        FakeSink(), clock=lambda: 100.0, on_event=events.append, cloud_recognizer=cloud,
    )
    return controller, runner, events


async def _say(controller: VoiceController) -> None:
    await controller._handle_utterance(AudioSegment(b"\x00\x00", 50.0, 51.0))
    await controller._settle_active()


# ---- Gemini (ADR 0109) ----


def _gemini_body(*texts: str, status: str = "completed") -> bytes:
    content = [{"type": "text", "text": text} for text in texts]
    steps = [{"type": "model_output", "content": content}]
    return json.dumps({"status": status, "steps": steps}).encode()


async def test_gemini_request_shape_and_key_header(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapters, "stored_endpoint_key", lambda endpoint_id: "gizli-test")
    server.body = _gemini_body("Artemis, Brave'i aç.")
    transcriber, audit = _transcriber(
        server, api_key=True, stt_cloud_protocol="gemini", stt_language="tr",
        stt_hotwords=("Artemis", "Brave"),
    )
    transcriber.endpoint = EndpointConfig(base_url=server.url + "/openai", api_key=True)
    pcm = b"\x01\x00" * 160
    assert await transcriber.transcribe(pcm) == "Artemis, Brave'i aç."
    path, headers, raw = server.requests[0]
    assert path == "/v1/interactions"  # OpenAI uyumlu kök değil, Google'ın kendi kökü
    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered["x-goog-api-key"] == "gizli-test" and "authorization" not in lowered
    body = json.loads(raw)
    assert body["model"] == "whisper-x"
    assert body["store"] is False  # ses Google'da etkileşim olarak saklanmaz
    assert body["generation_config"]["transcription_config"] == {
        "language_codes": ["tr-TR"], "custom_vocabulary": ["Artemis", "Brave"],
    }
    with wave.open(io.BytesIO(base64.b64decode(body["input"][0]["data"]))) as wav:
        assert (wav.getframerate(), wav.readframes(160)) == (16000, pcm)
    assert [event for event, _ in audit.records] == ["cloud_stt_transfer"]


async def test_gemini_auto_language_without_hints_sends_no_options(server: Server) -> None:
    server.body = _gemini_body("saat kaç")
    transcriber, _ = _transcriber(server, stt_cloud_protocol="gemini", stt_language="auto")
    await transcriber.transcribe(b"\x00\x00")
    assert "generation_config" not in json.loads(server.requests[0][2])


@pytest.mark.parametrize("body", [
    b'{"status": "completed"}', b'{"status": "completed", "steps": []}', _gemini_body(),
])
async def test_gemini_silence_is_empty_text(server: Server, body: bytes) -> None:
    server.body = body
    transcriber, _ = _transcriber(server, stt_cloud_protocol="gemini")
    assert await transcriber.transcribe(b"\x00\x00") == ""


@pytest.mark.parametrize("body", [
    b"html", b"[]", b"{}", b'{"text": "x"}', _gemini_body("yarım", status="failed"),
    b'{"status": "completed", "steps": [5]}',
    _gemini_body(5),  # type: ignore[arg-type]
])
async def test_gemini_malformed_answer_raises(server: Server, body: bytes) -> None:
    server.body = body
    transcriber, _ = _transcriber(server, stt_cloud_protocol="gemini")
    with pytest.raises(RuntimeError):
        await transcriber.transcribe(b"\x00\x00")


def test_gemini_protocol_requires_a_model() -> None:
    endpoints = {"google": {"base_url": "https://example.com/v1beta"}}
    voice = {"stt_mode": "hybrid", "stt_cloud_endpoint": "google", "stt_cloud_protocol": "gemini"}
    with pytest.raises(ValidationError):
        Settings.model_validate({"endpoints": endpoints, "voice": voice})
    Settings.model_validate({"endpoints": endpoints, "voice": {**voice, "stt_cloud_model": "m"}})


@pytest.mark.parametrize(
    ("protocol", "steered", "calls"),
    [("gemini", True, 0), ("gemini", False, 1), ("openai", True, 1)],
)
async def test_gemini_is_not_used_in_computer_mode(
    protocol: str, steered: bool, calls: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(VoiceController, "_steered", property(lambda self: steered))
    cloud = CloudFake("Artemis, saat kaç?")
    controller, runner, _ = _controller(
        ["artemis saat kac"], cloud, stt_cloud_protocol=protocol
    )
    try:
        await _say(controller)
        assert cloud.calls == calls
        assert runner.commands == ["saat kaç?" if calls else "saat kac"]
    finally:
        await controller.close()


async def test_wake_command_uses_cloud_text_and_strips_wake() -> None:
    cloud = CloudFake("Artemis, saat kaç?")
    controller, runner, _ = _controller(["artemis saat kac"], cloud)
    try:
        await _say(controller)
        assert cloud.calls == 1 and runner.commands == ["saat kaç?"]
    finally:
        await controller.close()


async def test_cloud_text_without_wake_is_used_whole() -> None:
    cloud = CloudFake("saat kaç")
    controller, runner, _ = _controller(["artemis saat kac"], cloud)
    try:
        await _say(controller)
        assert runner.commands == ["saat kaç"]
    finally:
        await controller.close()


async def test_wake_only_never_goes_to_cloud() -> None:
    cloud = CloudFake("Artemis")
    controller, runner, _ = _controller(["Artemis"], cloud)
    try:
        await _say(controller)
        assert cloud.calls == 0 and runner.commands == []
    finally:
        await controller.close()


async def test_followup_goes_to_cloud() -> None:
    cloud = CloudFake("hava nasıl")
    controller, runner, _ = _controller(["hava nasil"], cloud)
    controller._followup_until = 105.0
    try:
        await _say(controller)
        assert cloud.calls == 1 and runner.commands == ["hava nasıl"]
    finally:
        await controller.close()


async def test_continuous_mode_goes_to_cloud() -> None:
    cloud = CloudFake("hava nasıl")
    controller, runner, _ = _controller(["hava nasil"], cloud, continuous_mode=True)
    try:
        await _say(controller)
        assert cloud.calls == 1 and runner.commands == ["hava nasıl"]
    finally:
        await controller.close()


async def test_non_command_speech_never_goes_to_cloud() -> None:
    cloud = CloudFake("tv sesi")
    controller, runner, _ = _controller(["televizyon sesi"], cloud)
    try:
        await _say(controller)
        assert cloud.calls == 0 and runner.commands == []
    finally:
        await controller.close()


@pytest.mark.parametrize("failure", [RuntimeError("x"), OSError("x"), ValueError("x")])
async def test_cloud_failure_falls_back_to_local_text_and_logs_event(
    failure: Exception | str,
) -> None:
    cloud = CloudFake(failure)
    controller, runner, events = _controller(["artemis saat kac"], cloud)
    try:
        await _say(controller)
        assert runner.commands == ["saat kac"]
        fallback = [e for e in events if e.stage == "stt_cloud_fallback"]
        assert len(fallback) == 1 and fallback[0].reason == "stt_cloud_fallback"
    finally:
        await controller.close()


@pytest.mark.parametrize(
    "cloud_text", ["Artemis.", "", "  Artemis, ", "Artemis. Abone olmayı unutmayın."],
)
async def test_successful_cloud_wake_only_beats_hallucinated_local_tail(cloud_text: str) -> None:
    cloud = CloudFake(cloud_text)
    controller, runner, events = _controller(["Artemis tarayıcı"], cloud)
    try:
        await _say(controller)
        assert cloud.calls == 1 and runner.commands == []
        assert not [e for e in events if e.stage == "stt_cloud_fallback"]
        assert [e.outcome for e in events if e.stage == "terminal"] == ["ack"]
        assert controller._awaiting_followup
    finally:
        await controller.close()


async def test_fallback_event_does_not_invalidate_latency_sample() -> None:
    from artemis.channels.voice.metrics import _sample

    cloud = CloudFake(RuntimeError("x"))
    controller, _, events = _controller(["artemis saat kac"], cloud)
    try:
        await _say(controller)
        items = [e for e in events if e.utterance_id == events[0].utterance_id]
        assert "stt_cloud_fallback" in {e.stage for e in items}
        rest = [e for e in items if e.stage != "stt_cloud_fallback"]
        assert _sample(1, items)["invalid_timing"] == _sample(1, rest)["invalid_timing"]
        assert _sample(1, items)["timings"] == _sample(1, rest)["timings"]
    finally:
        await controller.close()


async def test_partial_decode_never_calls_cloud() -> None:
    cloud = CloudFake("x")
    controller, _, _ = _controller(["artemis saat kac"], cloud)
    try:
        controller.segmenter._active.append(b"\x00\x00")
        controller._start_partial_decode()
        await controller._settle_partial()
        assert cloud.calls == 0
    finally:
        await controller.close()


# ---- Ayarlar ve fabrika ----


def _settings(**voice: Any) -> Settings:
    return Settings(
        endpoints={"bulut": EndpointConfig(base_url="https://api.example.com/v1")},
        voice=VoiceConfig(**voice),
    )


def test_defaults_are_local() -> None:
    voice = VoiceConfig()
    assert (voice.stt_mode, voice.stt_cloud_endpoint, voice.stt_cloud_model) == ("local", "", "")


def test_hybrid_requires_known_endpoint_and_model() -> None:
    ok = {"stt_mode": "hybrid", "stt_cloud_endpoint": "bulut", "stt_cloud_model": "m"}
    assert _settings(**ok).voice.stt_mode == "hybrid"
    for bad in (
        {**ok, "stt_cloud_endpoint": ""}, {**ok, "stt_cloud_endpoint": "yok"},
        {**ok, "stt_cloud_model": ""}, {**ok, "stt_cloud_model": "  "},
    ):
        with pytest.raises(ValidationError):
            _settings(**bad)


def test_xai_protocol_allows_empty_model_openai_does_not() -> None:
    ok = {"stt_mode": "hybrid", "stt_cloud_endpoint": "bulut", "stt_cloud_protocol": "xai"}
    assert _settings(**ok).voice.stt_cloud_protocol == "xai"
    with pytest.raises(ValidationError):
        _settings(**{**ok, "stt_cloud_protocol": "openai"})
    with pytest.raises(ValidationError):
        _settings(**{**ok, "stt_cloud_endpoint": "yok"})
    assert VoiceConfig().stt_cloud_protocol == "openai"


async def test_xai_protocol_posts_to_stt_with_file_last_and_no_model(server: Server) -> None:
    audit = Audit()
    config = VoiceConfig(stt_mode="hybrid", stt_cloud_endpoint="bulut", stt_cloud_protocol="xai")
    transcriber = OpenAICompatibleTranscriber(
        config, "bulut", EndpointConfig(base_url=server.url, api_key=False), audit,  # type: ignore[arg-type]
    )
    assert await transcriber.transcribe(b"\x01\x00" * 160) == "bulut metni"
    path, _, body = server.requests[0]
    assert path == "/v1/stt"
    assert b'name="model"' not in body and b'name="response_format"' not in body
    assert b'name="language"\r\n\r\ntr' in body
    assert body.index(b'name="language"') < body.index(b'name="file"')
    assert body.count(b"Content-Disposition") == 2  # file son ve tek dosya parçası
    assert audit.records[0][0] == "cloud_stt_transfer"


async def test_xai_protocol_errors_leak_nothing(server: Server) -> None:
    server.status = 500
    server.body = b"gizli-govde"
    config = VoiceConfig(stt_mode="hybrid", stt_cloud_endpoint="bulut", stt_cloud_protocol="xai")
    transcriber = OpenAICompatibleTranscriber(
        config, "bulut", EndpointConfig(base_url=server.url, api_key=False), Audit(),  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeError) as info:
        await transcriber.transcribe(b"\x01\x00" * 160)
    assert "HTTP 500" in str(info.value) and "gizli-govde" not in str(info.value)
    assert server.url not in str(info.value)


def _runtime(settings: Settings) -> SimpleNamespace:
    return SimpleNamespace(settings=settings, audit=Audit(), runner=object())


def _patch_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory, "FasterWhisperRecognizer",
                        lambda _config: SimpleNamespace(prepare=lambda: None))
    monkeypatch.setattr(factory, "PiperSynthesizer",
                        lambda _config: SimpleNamespace(prepare=lambda: None))
    monkeypatch.setattr(factory, "SoundDeviceMicrophone", lambda *_a, **_k: object())
    monkeypatch.setattr(factory, "SoundDeviceSink", lambda: object())
    monkeypatch.setattr(factory, "WebRTCVAD", lambda _config: object())


async def test_factory_wires_cloud_recognizer_only_in_hybrid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_factory(monkeypatch)
    hybrid = _settings(
        stt_mode="hybrid", stt_cloud_endpoint="bulut", stt_cloud_model="m",
        stt_hotwords=("Artemis", "tarayıcı"),
    )
    seen: list[VoiceConfig] = []
    monkeypatch.setattr(factory, "FasterWhisperRecognizer",
                        lambda config: seen.append(config) or SimpleNamespace(prepare=lambda: None))
    controller = await factory.build_voice_controller(
        _runtime(hybrid), lambda _: None, lambda _: None
    )
    assert isinstance(controller.cloud_recognizer, OpenAICompatibleTranscriber)
    # Hybrid'de yerel tanıyıcı yalnız uyandırma sözcüğünü ipucu alır.
    assert seen[0].stt_hotwords == ("artemis",)
    # Gemini'de bilgisayar kipi ve yedek yerel metinle çalışır; uygulama adı ipuçları kalır.
    gemini = _settings(
        stt_mode="hybrid", stt_cloud_endpoint="bulut", stt_cloud_model="m",
        stt_cloud_protocol="gemini", stt_hotwords=("Artemis", "tarayıcı"),
    )
    await factory.build_voice_controller(_runtime(gemini), lambda _: None, lambda _: None)
    assert seen[1].stt_hotwords == ("Artemis", "tarayıcı")
    local = await factory.build_voice_controller(
        _runtime(_settings()), lambda _: None, lambda _: None
    )
    assert local.cloud_recognizer is None
