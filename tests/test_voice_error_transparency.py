"""Ses başlatma ve oturum hata şeffaflığı: aşama tespiti, denetim ve ham metin sızmama testleri."""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.brain.fake import ScriptedProvider
from artemis.channels.desktop.bridge import DesktopBridge, State, format_voice_error
from artemis.channels.runtime import AuditObserver, Runtime, create_runtime
from artemis.channels.voice import factory
from artemis.channels.voice.contracts import VoiceConfigError
from artemis.channels.voice.ema_pin import EMA_OUTDATED_MSG, EMA_TAMPERED_MSG
from artemis.channels.voice.ema_synthesizer import EMA_NOT_INSTALLED_MSG
from artemis.channels.voice.factory import (
    VOICE_STAGE_MESSAGES,
    tag_voice_stage,
    voice_stage_of,
)
from artemis.config.settings import EndpointConfig, ModelConfig, Settings, VoiceConfig
from artemis.safety.audit import AuditLog
from artemis.tools.registry import ToolRegistry


def _bridge_fixture(tmp_path: Path, voice_factory: Any) -> tuple[DesktopBridge, Path]:
    state_dir = tmp_path / "state"
    audit_path = tmp_path / "audit.jsonl"
    settings = Settings(
        workspace=tmp_path,
        state_dir=state_dir,
        audit_path=audit_path,
        primary_model="fake",
        models={
            "fake": ModelConfig(
                provider="ollama",
                model="fake",
                input_per_million=Decimal(0),
                output_per_million=Decimal(0),
                light_mode=False,
            )
        },
    )

    def build(config_path: Path, approve: Any, on_record: AuditObserver) -> Runtime:
        return create_runtime(
            config_path,
            approve,
            settings=settings,
            provider=ScriptedProvider([]),
            registry=ToolRegistry(),
            audit=AuditLog(settings.audit_path, on_record),
        )

    bridge = DesktopBridge(tmp_path / "unused.yaml", build, voice_factory=voice_factory)
    seen: list[Any] = []
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        for event in bridge.poll_events(64):
            seen.append(event)
            if isinstance(event, State) and event.state == "ready":
                return bridge, settings.audit_path
            if isinstance(event, State) and event.state == "error":
                bridge.shutdown()
                raise AssertionError(f"Bridge hata verdi: {event.message!r}")
        time.sleep(0.01)
    bridge.shutdown()
    raise AssertionError(f"Bridge hazır olmadı: {seen!r}")


def _collect_until_voice_off(bridge: DesktopBridge, timeout: float = 5.0) -> list[Any]:
    seen: list[Any] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        seen.extend(bridge.poll_events(64))
        if any(
            isinstance(e, State) and e.state == "voice" and e.message == "off" for e in seen
        ):
            return seen
        time.sleep(0.01)
    raise AssertionError(f"voice off olayı gelmedi: {seen!r}")


def _read_audit(audit_path: Path) -> list[dict[str, Any]]:
    if not audit_path.is_file():
        return []
    return [
        json.loads(line)
        for line in audit_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_format_voice_error_stages_never_leak_raw_exception_text() -> None:
    leak = r"C:\Users\gizli\ayar=gizli-deger-123"
    for stage, expected_reason in VOICE_STAGE_MESSAGES.items():
        err = tag_voice_stage(OSError(leak), stage)
        got_stage, err_type, ui_msg, audit_msg = format_voice_error(err, phase="start")
        assert got_stage == stage
        assert err_type == "OSError"
        assert expected_reason in ui_msg
        assert "(OSError)" in ui_msg
        assert leak not in ui_msg
        assert leak not in audit_msg
        assert expected_reason in audit_msg


@pytest.mark.parametrize(
    "known_msg",
    [EMA_NOT_INSTALLED_MSG, EMA_OUTDATED_MSG, EMA_TAMPERED_MSG],
)
def test_format_voice_error_preserves_known_artemis_messages(known_msg: str) -> None:
    err = tag_voice_stage(RuntimeError(known_msg), "tts_ema")
    stage, err_type, ui_msg, audit_msg = format_voice_error(err, phase="start")
    assert stage == "tts_ema"
    assert err_type == "RuntimeError"
    assert known_msg in ui_msg
    assert audit_msg == known_msg


def test_format_voice_error_config_error_vs_untrusted_value_errors() -> None:
    start_err = tag_voice_stage(
        VoiceConfigError("voice.edge_voice açıkça ayarlanmalı."), "tts_edge"
    )
    stage, err_type, ui_msg, audit_msg = format_voice_error(start_err, phase="start")
    assert stage == "tts_edge"
    assert err_type == "VoiceConfigError"
    assert "voice.edge_voice açıkça ayarlanmalı." in ui_msg
    # Denetim ham ayar hatasını değil, güvenli aşama sabitini yazar.
    assert audit_msg == "Edge ses sentezi başlatılamadı (VoiceConfigError)"

    # JSONDecodeError, UnicodeDecodeError veya üçüncü taraf ham ValueError UI'a sızmaz.
    secret_path = r"C:\Users\gizli\models\tr_TR.onnx.json"
    json_err = tag_voice_stage(
        json.JSONDecodeError(f"bozuk dosya: {secret_path}", "{bad", 1), "tts_piper"
    )
    j_stage, j_type, j_ui, j_audit = format_voice_error(json_err, phase="start")
    assert j_stage == "tts_piper"
    assert j_type == "JSONDecodeError"
    assert secret_path not in j_ui
    assert secret_path not in j_audit
    assert "Piper ses sentezi başlatılamadı" in j_ui
    assert "(JSONDecodeError)" in j_ui

    third_party_err = tag_voice_stage(
        ValueError(f"invalid graph at {secret_path}"), "stt_whisper"
    )
    v_stage, v_type, v_ui, v_audit = format_voice_error(third_party_err, phase="start")
    assert v_stage == "stt_whisper"
    assert v_type == "ValueError"
    assert secret_path not in v_ui
    assert secret_path not in v_audit
    assert "konuşma tanıma modeli yüklenemedi" in v_ui
    assert "(ValueError)" in v_ui

    unicode_err = tag_voice_stage(
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, f"bad byte in {secret_path}"), "tts_piper"
    )
    u_stage, u_type, u_ui, u_audit = format_voice_error(unicode_err, phase="start")
    assert u_stage == "tts_piper"
    assert u_type == "UnicodeDecodeError"
    assert secret_path not in u_ui
    assert secret_path not in u_audit

    # _run_voice içinde gelen VoiceConfigError bile ham metni arayüze sızdırmaz.
    run_secret = r"C:\leak\run_value_error"
    run_err = VoiceConfigError(run_secret)
    r_stage, r_type, r_ui, r_audit = format_voice_error(run_err, phase="run")
    assert r_stage == "voice_session"
    assert r_type == "VoiceConfigError"
    assert run_secret not in r_ui
    assert run_secret not in r_audit
    assert "ses oturumu durdu" in r_ui


def test_format_voice_error_unknown_stage_includes_type_only() -> None:
    leak = "raw-untagged-leak-text"
    stage, err_type, ui_msg, audit_msg = format_voice_error(RuntimeError(leak), phase="start")
    assert stage == "unknown"
    assert err_type == "RuntimeError"
    assert "(RuntimeError)" in ui_msg
    assert leak not in ui_msg
    assert leak not in audit_msg


def _patch_basic_voice_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        factory, "FasterWhisperRecognizer", lambda _c: SimpleNamespace(prepare=lambda: None)
    )
    monkeypatch.setattr(
        factory, "PiperSynthesizer", lambda _c: SimpleNamespace(prepare=lambda: None)
    )
    monkeypatch.setattr(factory, "SoundDeviceMicrophone", lambda *_a, **_kw: object())
    monkeypatch.setattr(factory, "SoundDeviceSink", lambda *_a, **_kw: object())
    monkeypatch.setattr(factory, "WebRTCVAD", lambda _c: object())
    monkeypatch.setattr(factory, "SileroVAD", lambda **_kw: object())
    monkeypatch.setattr(factory, "SmartTurnDetector", lambda **_kw: object())


def _fake_runtime(voice: VoiceConfig, endpoints: dict[str, EndpointConfig] | None = None) -> Any:
    return SimpleNamespace(
        settings=SimpleNamespace(voice=voice, endpoints=endpoints or {}, models={}),
        audit=object(),
        runner=object(),
    )


async def test_factory_tags_stt_whisper_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_basic_voice_deps(monkeypatch)

    def broken_prepare() -> None:
        raise OSError(r"C:\leak\cublas64_12.dll missing")

    monkeypatch.setattr(
        factory, "FasterWhisperRecognizer", lambda _c: SimpleNamespace(prepare=broken_prepare)
    )
    with pytest.raises(OSError) as exc_info:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig()), lambda _: None, lambda _: None  # type: ignore[arg-type]
        )
    assert voice_stage_of(exc_info.value) == "stt_whisper"


async def test_factory_tags_tts_ema_and_piper_and_edge_and_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_basic_voice_deps(monkeypatch)
    def fail_ema() -> None:
        raise RuntimeError(EMA_NOT_INSTALLED_MSG)

    monkeypatch.setattr(
        factory, "EmaSynthesizer", lambda _c: SimpleNamespace(prepare=fail_ema)
    )
    with pytest.raises(RuntimeError) as exc_ema:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig(tts_backend="ema")),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_ema.value) == "tts_ema"

    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "PiperSynthesizer",
        lambda _c: SimpleNamespace(prepare=lambda: (_ for _ in ()).throw(OSError("leak.onnx"))),
    )
    with pytest.raises(OSError) as exc_piper:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig(tts_backend="piper")),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_piper.value) == "tts_piper"

    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "EdgeTTSynthesizer",
        lambda *_a: (_ for _ in ()).throw(ImportError("edge-tts yok")),
    )
    with pytest.raises(ImportError) as exc_edge:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig(tts_backend="edge", allow_cloud_tts_text=True)),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_edge.value) == "tts_edge"

    _patch_basic_voice_deps(monkeypatch)
    endpoint = EndpointConfig(base_url="https://api.example.com/v1")
    monkeypatch.setattr(
        factory,
        "CloudSpeechSynthesizer",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("cloud-leak")),
    )
    with pytest.raises(RuntimeError) as exc_cloud:
        await factory.build_voice_controller(
            _fake_runtime(
                VoiceConfig(
                    tts_backend="cloud",
                    tts_local_fallback=False,
                    allow_cloud_tts_text=True,
                    tts_cloud_endpoint="ep",
                    tts_cloud_model="tts-1",
                ),
                endpoints={"ep": endpoint},
            ),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_cloud.value) == "tts_cloud"


async def test_factory_tags_microphone_sink_stt_cloud_and_vad(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "SoundDeviceMicrophone",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("portaudio-mic")),
    )
    with pytest.raises(OSError) as exc_mic:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig()), lambda _: None, lambda _: None  # type: ignore[arg-type]
        )
    assert voice_stage_of(exc_mic.value) == "microphone"

    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "SoundDeviceSink",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("portaudio-sink")),
    )
    with pytest.raises(OSError) as exc_sink:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig()), lambda _: None, lambda _: None  # type: ignore[arg-type]
        )
    assert voice_stage_of(exc_sink.value) == "sink"

    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "OpenAICompatibleTranscriber",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("stt-cloud-leak")),
    )
    endpoint = EndpointConfig(base_url="https://api.example.com/v1")
    with pytest.raises(RuntimeError) as exc_cstt:
        await factory.build_voice_controller(
            _fake_runtime(
                VoiceConfig(stt_mode="hybrid", stt_cloud_endpoint="ep"),
                endpoints={"ep": endpoint},
            ),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_cstt.value) == "stt_cloud"

    _patch_basic_voice_deps(monkeypatch)
    monkeypatch.setattr(
        factory,
        "WebRTCVAD",
        lambda _c: (_ for _ in ()).throw(ImportError("webrtcvad yok")),
    )
    with pytest.raises(ImportError) as exc_vad:
        await factory.build_voice_controller(
            _fake_runtime(VoiceConfig(vad_backend="webrtc")),
            lambda _: None,  # type: ignore[arg-type]
            lambda _: None,
        )
    assert voice_stage_of(exc_vad.value) == "vad"


def test_bridge_start_voice_emits_stage_message_and_audit(tmp_path: Path) -> None:
    leak = r"C:\Users\gizli\whisper\model.bin"

    async def broken_factory(_runtime: Any, _run: Any, _on_state: Any) -> Any:
        raise tag_voice_stage(OSError(leak), "stt_whisper")

    bridge, audit_path = _bridge_fixture(tmp_path, broken_factory)
    try:
        assert bridge.start_voice()
        events = _collect_until_voice_off(bridge)
        errors = [e for e in events if isinstance(e, State) and e.state == "voice_error"]
        assert len(errors) == 1
        assert errors[0].message == "Ses açılamadı: konuşma tanıma modeli yüklenemedi (OSError)"
        assert leak not in errors[0].message

        records = [r for r in _read_audit(audit_path) if r.get("event") == "voice_start_failed"]
        assert len(records) == 1
        assert records[0]["stage"] == "stt_whisper"
        assert records[0]["error_type"] == "OSError"
        assert records[0]["phase"] == "start"
        assert leak not in json.dumps(records[0], ensure_ascii=False)
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_bridge_run_voice_failure_emits_stage_message_and_audit(tmp_path: Path) -> None:
    leak = r"C:\Users\gizli\portaudio-leak-device"

    class FailingController:
        def __init__(self) -> None:
            self.on_event: Any = None

        async def run(self) -> None:
            raise tag_voice_stage(OSError(leak), "microphone")

        def request_stop(self) -> None:
            return

        async def close(self) -> None:
            return

    async def ok_factory(_runtime: Any, _run: Any, _on_state: Any) -> Any:
        return FailingController()

    bridge, audit_path = _bridge_fixture(tmp_path, ok_factory)
    try:
        assert bridge.start_voice()
        events = _collect_until_voice_off(bridge)
        errors = [e for e in events if isinstance(e, State) and e.state == "voice_error"]
        assert len(errors) == 1
        assert errors[0].message == "Ses açılamadı: mikrofon açılamadı (OSError)"
        assert leak not in errors[0].message

        records = [r for r in _read_audit(audit_path) if r.get("event") == "voice_start_failed"]
        assert len(records) == 1
        assert records[0]["stage"] == "microphone"
        assert records[0]["error_type"] == "OSError"
        assert records[0]["phase"] == "run"
        assert leak not in json.dumps(records[0], ensure_ascii=False)
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)
