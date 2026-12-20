"""Qt'siz masaüstü köprüsünün onay ve tek tur sözleşmesi."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from _wait import wait_until
from pydantic import BaseModel, ConfigDict

from artemis.brain.fake import ScriptedProvider
from artemis.brain.models import Completion, ToolCall
from artemis.channels.desktop.bridge import (
    Activity,
    ActivityGap,
    Approval,
    DesktopBridge,
    Failed,
    Finished,
    Proactive,
    State,
    VoiceCommand,
)
from artemis.channels.runtime import AuditObserver, Runtime, create_runtime
from artemis.channels.voice.contracts import VoiceConfigError
from artemis.channels.voice.telemetry import VoiceTimingEvent
from artemis.config.settings import ModelConfig, Settings, VoiceConfig
from artemis.safety.audit import AuditLog
from artemis.safety.gate import TAINT_NOTICE
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult
from artemis.tools.registry import ToolRegistry


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str


class ExternalRead(BaseTool):
    name = "external_read"
    description = "Geçici dosyadan örnek veri okur."
    args_model = EmptyArgs
    risk = Risk.READ_ONLY
    external = True
    label = "Harici veri okuma"
    done_label = "Harici veri okundu"

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        return ToolResult(success=True, status="ok", message="Okundu.", data={"value": "örnek"})


class SiteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str


class SiteRead(BaseTool):
    name = "site_read"
    description = "Sahte sayfa okur."
    args_model = SiteArgs
    risk = Risk.SIDE_EFFECT
    external = True

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        return ToolResult(success=True, status="ok", message="Okundu.")


class ConfirmWrite(BaseTool):
    name = "confirm_write"
    description = "İzole test dosyasını yazar."
    args_model = WriteArgs
    risk = Risk.SIDE_EFFECT
    label = "Dosya yazma"
    done_label = "Dosya yazıldı"

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = WriteArgs.model_validate(arguments)
        (context.workspace / args.path).write_text("yazıldı", encoding="utf-8")
        return ToolResult(success=True, status="ok", message="Yazıldı.")


_event_cache: dict[DesktopBridge, list[Any]] = {}


def _wait_for(bridge: DesktopBridge, kind: type[Any], timeout: float = 2.0) -> Any:
    cached = _event_cache.setdefault(bridge, [])
    for index, event in enumerate(cached):
        if isinstance(event, kind):
            return cached.pop(index)
    found: list[Any] = []

    def poll() -> bool:
        for event in bridge.poll_events():
            if isinstance(event, kind):
                found.append(event)
                return True
            cached.append(event)
        return False

    if wait_until(poll, timeout):
        return found[0]
    raise AssertionError(f"{kind.__name__} olayı gelmedi")


def _fixture(
    tmp_path: Path,
    responses: list[Completion],
    *,
    max_seconds: float = 1.0,
    provider_override: Any = None,
    voice_factory: Any = None,
    voice: VoiceConfig | None = None,
) -> DesktopBridge:
    settings = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="fake",
        models={
            "fake": ModelConfig(
                provider="ollama",
                model="fake",
                input_per_million=Decimal(0),
                output_per_million=Decimal(0),
                light_mode=False,  # sahte araç kayıt dışı: tam set ölçülür (ADR 0092)
            )
        },
        max_seconds=max_seconds,
        voice=voice if voice is not None else VoiceConfig(),
    )
    registry = ToolRegistry()
    registry.register(ExternalRead)
    registry.register(ConfirmWrite)
    registry.register(SiteRead)
    provider = ScriptedProvider(responses)

    def factory(
        _config: Path, approve: Any, on_record: AuditObserver
    ) -> Runtime:
        return create_runtime(
            _config,
            approve,
            settings=settings,
            provider=provider_override if provider_override is not None else provider,
            registry=registry,
            audit=AuditLog(settings.audit_path, on_record),
        )

    bridge = DesktopBridge(tmp_path / "unused.yaml", factory, voice_factory=voice_factory)
    # İşçinin açılışı (runtime, SQLite, denetim dosyası) yüklü Windows CI'da 2 sn'yi aşabiliyor
    # (run 75). Süre yalnız başarı yolunun bütçesidir: hazır olunca hemen döner, hiçbir test
    # zaman aşımına güvenmez; bu yüzden uzun bütçe hiçbir doğrulamayı gevşetmez.
    assert _wait_for(bridge, State, timeout=10.0).state == "ready"
    return bridge


def _collect_until(bridge: DesktopBridge, done: Any, timeout: float = 3.0) -> list[Any]:
    """Olayları sırayla toplar; ``done(olaylar)`` doğru olunca döner."""
    cached = _event_cache.setdefault(bridge, [])
    collected = list(cached)
    cached.clear()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in bridge.poll_events():
            if done(collected):
                # Koşul sağlandıktan sonra aynı okumada gelen olaylar (ör. hemen ardından
                # gelen Approval) kaybolmasın; sonraki _wait_for önbellekten bulur.
                cached.append(event)
            else:
                collected.append(event)
        if done(collected):
            return collected
        time.sleep(0.005)
    raise AssertionError("beklenen olay zamanında gelmedi")


def _has_state(events: list[Any], state: str, request_id: str | None = None) -> bool:
    return any(
        isinstance(event, State)
        and event.state == state
        and (request_id is None or event.request_id == request_id)
        for event in events
    )


class FakeVoice:
    """Mikrofonsuz sahte denetleyici; komutları köprünün run_command'ına yollar."""

    def __init__(self, run_command: Any, on_state: Any, first_command: str | None) -> None:
        self._run_command = run_command
        self._on_state = on_state
        self._first_command = first_command
        self._pending: deque[str] = deque()
        self._stopped = threading.Event()
        self.results: list[Any] = []
        # Köprünün duraklatma ve devam çağrılarının sırası; onay bu sırayı doğrular.
        self.log: list[str] = []
        self.closed = False

    def send(self, text: str) -> None:
        self._pending.append(text)

    async def run(self) -> None:
        self._on_state("listening")
        if self._first_command is not None:
            await self._handle(self._first_command)
        while not self._stopped.is_set():
            if self._pending:
                await self._handle(self._pending.popleft())
            else:
                await asyncio.sleep(0.005)

    async def _handle(self, text: str) -> None:
        self._on_state("thinking")
        self.results.append(await self._run_command(text))
        self._on_state("listening")

    def request_stop(self) -> None:
        self._stopped.set()

    def pause_for_approval(self) -> None:
        self.log.append("pause")

    def resume_after_approval(self) -> None:
        self.log.append("resume")

    async def close(self) -> None:
        self.closed = True


def _voice_factory(created: list[FakeVoice], first_command: str | None = None) -> Any:
    async def factory(runtime: Any, run_command: Any, on_state: Any) -> FakeVoice:
        fake = FakeVoice(run_command, on_state, first_command)
        created.append(fake)
        return fake

    return factory


def _tool_scenario() -> list[Completion]:
    return [
        Completion(
            tool_calls=[
                ToolCall(id="read", name="external_read", arguments={}),
                ToolCall(
                    id="write",
                    name="confirm_write",
                    arguments={"path": "target.txt"},
                ),
            ]
        ),
        Completion(content="Tamamlandı."),
    ]


@pytest.mark.parametrize("approved", [False, True])
def test_bridge_uses_gate_taint_and_exact_validated_arguments(tmp_path, approved):
    bridge = _fixture(tmp_path, _tool_scenario())
    try:
        request_id = bridge.submit("oku ve yaz")
        assert request_id is not None
        assert bridge.submit("ikinci tur") is None
        prompt = _wait_for(bridge, Approval)
        assert prompt.request_id == request_id
        assert prompt.tool_name == "confirm_write"
        assert prompt.arguments == {"path": "target.txt"}
        assert "dış bir içerik okunduktan sonra" in prompt.notice
        assert bridge.decide(
            prompt.request_id, prompt.turn_id, prompt.approval_id, approved
        )
        result = _wait_for(bridge, Finished).result
        assert (tmp_path / "target.txt").exists() is approved
        if approved:
            assert result.stop_reason == "completed"
        else:
            assert result.stop_reason in {"completed", "denied_repeat"}
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_cancel_during_approval_invalidates_future_and_stale_decision(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    try:
        request_id = bridge.submit("oku ve yaz")
        assert request_id is not None
        prompt = _wait_for(bridge, Approval)
        assert bridge.cancel(request_id)
        assert not bridge.decide(
            prompt.request_id, prompt.turn_id, prompt.approval_id, True
        )
        assert _wait_for(bridge, Finished).result.stop_reason == "cancelled"
        assert not (tmp_path / "target.txt").exists()
        assert bridge.decide(
            prompt.request_id, prompt.turn_id, prompt.approval_id, True
        ) is False
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_immediate_cancel_before_worker_starts_rejects_turn(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    entered = threading.Event()
    release = threading.Event()

    def block_worker() -> None:
        entered.set()
        release.wait(2)

    try:
        assert bridge._loop is not None
        bridge._loop.call_soon_threadsafe(block_worker)
        assert entered.wait(2)
        request_id = bridge.submit("oku ve yaz")
        assert request_id is not None
        assert bridge.cancel(request_id)
        release.set()
        deadline = time.monotonic() + 2
        cancelled = False
        while time.monotonic() < deadline and not cancelled:
            cancelled = any(
                isinstance(event, State)
                and event.state == "cancelled"
                and event.request_id == request_id
                for event in bridge.poll_events()
            )
            time.sleep(0.005)
        assert cancelled
        assert not (tmp_path / "target.txt").exists()
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_shutdown_before_queued_start_still_stops_worker(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    entered = threading.Event()
    release = threading.Event()

    def block_worker() -> None:
        entered.set()
        release.wait(2)

    try:
        assert bridge._loop is not None
        bridge._loop.call_soon_threadsafe(block_worker)
        assert entered.wait(2)
        assert bridge.submit("oku ve yaz") is not None
        bridge.shutdown()
        release.set()
        assert bridge._stopped.wait(2)
        assert not (tmp_path / "target.txt").exists()
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_shutdown_waits_for_cancelled_provider_cleanup(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class IgnoresTaskCancellation:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            started.set()
            try:
                await asyncio.to_thread(release.wait)
            except asyncio.CancelledError:
                await asyncio.to_thread(release.wait)
            return Completion(content="Temizlik tamamlandı.")

    bridge = _fixture(
        tmp_path,
        [],
        provider_override=IgnoresTaskCancellation(),
    )
    try:
        request_id = bridge.submit("bekle")
        assert request_id is not None
        assert started.wait(2)
        assert bridge.cancel(request_id)
        state = _wait_for(bridge, State, timeout=2)
        while state.state != "cleanup_pending":
            state = _wait_for(bridge, State, timeout=2)
        assert bridge.submit("temizlik bitmeden çalışma") is None

        bridge.shutdown()
        assert not bridge._stopped.wait(0.1)
        release.set()
        assert bridge._stopped.wait(2)
        assert bridge.submit("işçi durdu") is None
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_shutdown_gives_up_on_stuck_cleanup_after_bound_and_audits(tmp_path, monkeypatch):
    """Hiç bitmeyen temizlik uygulamayı sonsuza dek "Temizleniyor…"da tutmamalı."""
    from artemis.channels.desktop import bridge as bridge_module

    monkeypatch.setattr(bridge_module, "SHUTDOWN_CLEANUP_SECONDS", 0.3)
    monkeypatch.setattr(bridge_module, "SHUTDOWN_EXECUTOR_SECONDS", 0.3)
    started = threading.Event()
    release = threading.Event()

    class NeverCleans:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            started.set()
            while True:
                try:
                    await asyncio.to_thread(release.wait)
                    return Completion(content="bitti")
                except asyncio.CancelledError:
                    continue

    bridge = _fixture(tmp_path, [], provider_override=NeverCleans())
    try:
        request_id = bridge.submit("bekle")
        assert request_id is not None
        assert started.wait(2)
        bridge.cancel(request_id)
        bridge.shutdown()
        assert bridge._stopped.wait(3)
        assert "shutdown_cleanup_timeout" in (tmp_path / "audit.jsonl").read_text(
            encoding="utf-8"
        )
    finally:
        release.set()
        bridge.shutdown()


def test_approval_timeout_fails_closed_and_cleanup_completes(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario(), max_seconds=0.5)
    try:
        request_id = bridge.submit("oku ve yaz")
        assert request_id is not None
        prompt = _wait_for(bridge, Approval)
        result = _wait_for(bridge, Finished, timeout=2.0).result
        assert result.stop_reason in {"timeout", "denied_repeat"}
        assert not (tmp_path / "target.txt").exists()
        assert not bridge.decide(
            prompt.request_id, prompt.turn_id, prompt.approval_id, True
        )
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_shutdown_rejects_pending_approval_before_worker_stops(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    request_id = bridge.submit("oku ve yaz")
    assert request_id is not None
    prompt = _wait_for(bridge, Approval)
    bridge.shutdown()
    assert bridge._stopped.wait(2)
    assert not bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, True)
    assert not (tmp_path / "target.txt").exists()


def test_factory_failure_is_sanitized_and_worker_stops(tmp_path):
    def broken_factory(_config: Path, _approve: Any, _observer: AuditObserver) -> Runtime:
        raise ValueError("synthetic-secret must not escape")

    bridge = DesktopBridge(tmp_path / "bad.yaml", broken_factory)
    failure = _wait_for(bridge, Failed)
    assert failure.error_type == "ValueError"
    assert "synthetic-secret" not in failure.message
    assert bridge._stopped.wait(2)
    assert bridge.submit("yaz") is None
    bridge.shutdown()


def test_runtime_failure_is_sanitized_and_worker_recovers(tmp_path):
    class BrokenProvider:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            raise KeyError("synthetic-secret")

    bridge = _fixture(tmp_path, [], provider_override=BrokenProvider())
    try:
        request_id = bridge.submit("sor")
        assert request_id is not None
        failure = _wait_for(bridge, Failed)
        assert failure.request_id == request_id
        assert failure.error_type == "KeyError"
        assert "synthetic-secret" not in failure.message
        assert not bridge.stopped
        second_id = bridge.submit("yeniden dene")
        assert second_id is not None
        second_failure = _wait_for(bridge, Failed)
        assert second_failure.request_id == second_id
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_audit_view_is_redacted_bounded_and_reports_gaps(tmp_path, monkeypatch):
    bridge = _fixture(tmp_path, [Completion(content="bitti")])
    try:
        monkeypatch.setenv("ARTEMIS_TEST_SECRET", "synthetic-secret")
        assert bridge._runtime is not None
        for index in range(300):
            bridge._runtime.audit.emit("inspection", value=f"synthetic-secret-{index}")
        events = bridge.poll_events(limit=512)
        activities = [event for event in events if isinstance(event, Activity)]
        gaps = [event for event in events if isinstance(event, ActivityGap)]
        assert len(activities) <= 256
        assert gaps and gaps[0].dropped_count > 0
        stored = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        assert "synthetic-secret" not in json.dumps(stored)
        assert all("synthetic-secret" not in json.dumps(event.fields) for event in activities)
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_large_audit_summary_preserves_routing_and_tool_result_metadata(tmp_path):
    bridge = _fixture(tmp_path, [Completion(content="ready")])
    try:
        bridge._on_record(
            {
                "event": "tool_result",
                "turn_id": "old-turn-id",
                "tool": "demo_write_memory",
                "result": {
                    "status": "sent",
                    "success": False,
                    "message": "Komut gönderildi; sonuç doğrulanmadı.",
                    "data": {"large": "x" * 20_000},
                },
            }
        )
        events = bridge.poll_events()
        activity = next(event for event in events if isinstance(event, Activity))
        assert activity.request_id is None
        assert activity.turn_id == "old-turn-id"
        assert activity.fields["tool"] == "demo_write_memory"
        assert activity.fields["result"] == {
            "status": "sent",
            "success": False,
            "message": "Komut gönderildi; sonuç doğrulanmadı.",
        }
        assert activity.fields["summary"]
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_reset_conversation_refused_while_active_and_announced_when_idle(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    class BlockingProvider:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            entered.set()
            await asyncio.to_thread(release.wait, 2)
            return Completion(content="bitti")

    bridge = _fixture(tmp_path, [], provider_override=BlockingProvider())
    try:
        request_id = bridge.submit("bekle")
        assert request_id is not None
        assert entered.wait(2)
        assert bridge.reset_conversation() is False
        release.set()
        # Bitiş "ready" durumuyla duyurulur; sıfırlama yalnız boşta kabul edilir.
        state = _wait_for(bridge, State, timeout=2)
        while not (state.state == "ready" and state.request_id == request_id):
            state = _wait_for(bridge, State, timeout=2)
        assert bridge.reset_conversation() is True
        state = _wait_for(bridge, State, timeout=2)
        while state.state != "context_reset":
            state = _wait_for(bridge, State, timeout=2)
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_turn_shares_request_id_and_forwards_states(tmp_path):
    created: list[FakeVoice] = []
    bridge = _fixture(
        tmp_path,
        [Completion(content="Dosyalar listelendi.")],
        voice_factory=_voice_factory(created, first_command="dosyaları listele"),
    )
    try:
        assert bridge.start_voice()
        events = _collect_until(bridge, lambda items: _has_state(items, "ready") and any(
            isinstance(item, Finished) for item in items
        ))
        voice_states = [
            event.message for event in events if isinstance(event, State) and event.state == "voice"
        ]
        assert voice_states[:2] == ["preparing", "listening"]
        command = next(event for event in events if isinstance(event, VoiceCommand))
        assert command.text == "dosyaları listele"
        finished = next(event for event in events if isinstance(event, Finished))
        assert finished.request_id == command.request_id
        assert finished.result.text == "Dosyalar listelendi."
        assert created[0].results[0].text == "Dosyalar listelendi."
        assert bridge.voice_active

        assert bridge.stop_voice()
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
        assert not bridge.voice_active
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def _has_state_message(events: list[Any], state: str, message: str) -> bool:
    return any(
        isinstance(event, State) and event.state == state and event.message == message
        for event in events
    )


@pytest.mark.parametrize("approved", [False, True])
def test_voice_approval_goes_through_broker_and_pauses_the_microphone(tmp_path, approved):
    created: list[FakeVoice] = []
    bridge = _fixture(
        tmp_path,
        _tool_scenario(),
        voice_factory=_voice_factory(created, first_command="dosyayı yaz"),
    )
    try:
        assert bridge.start_voice()
        events = _collect_until(bridge, lambda items: any(
            isinstance(item, VoiceCommand) for item in items
        ))
        command = next(event for event in events if isinstance(event, VoiceCommand))
        fake = created[0]
        prompt = _wait_for(bridge, Approval)
        assert prompt.request_id == command.request_id
        assert prompt.tool_name == "confirm_write"
        # Onay penceresi açılmadan mikrofon duraklatılmış olmalı; karar gelene dek devam yok.
        assert fake.log == ["pause"]
        assert bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, approved)
        finished = _wait_for(bridge, Finished).result
        assert fake.log == ["pause", "resume"]
        assert (tmp_path / "target.txt").exists() is approved
        if not approved:
            assert finished.stop_reason in {"completed", "denied_repeat"}
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_command_while_typed_request_is_busy_and_skips_runner(tmp_path):
    entered = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    class BlockingProvider:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            calls.append("provider")
            entered.set()
            await asyncio.to_thread(release.wait, 2)
            return Completion(content="bitti")

    created: list[FakeVoice] = []
    bridge = _fixture(
        tmp_path, [], provider_override=BlockingProvider(), voice_factory=_voice_factory(created)
    )
    try:
        assert bridge.start_voice()
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "listening"))
        typed_id = bridge.submit("yazılı istek")
        assert typed_id is not None
        assert entered.wait(2)
        created[0].send("dosyaları listele")
        deadline = time.monotonic() + 2
        while not created[0].results and time.monotonic() < deadline:
            time.sleep(0.005)
        assert created[0].results[0].stop_reason == "busy"
        # Meşgul sesli komut çalıştırıcıya hiç gitmez ve kendi isteğini açmaz.
        assert calls == ["provider"]
        seen = _collect_until(bridge, lambda items: _has_state(items, "ready", typed_id))
        assert not any(isinstance(event, VoiceCommand) for event in seen)
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_factory_config_error_shows_its_reason(tmp_path):
    async def paid_blocked(_runtime: Any, _run: Any, _on_state: Any) -> None:
        raise VoiceConfigError("Ücretli ses modeli için tts_cloud_allow_paid açık olmalı")

    bridge = _fixture(tmp_path, [], voice_factory=paid_blocked)
    try:
        assert bridge.start_voice()
        events = _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
        errors = [
            event for event in events if isinstance(event, State) and event.state == "voice_error"
        ]
        assert len(errors) == 1
        assert errors[0].message.startswith("Ses açılamadı: Ücretli ses modeli")
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_factory_failure_reports_error_and_typed_requests_still_work(tmp_path):
    async def broken(_runtime: Any, _run: Any, _on_state: Any) -> None:
        raise OSError("synthetic-device-missing")

    bridge = _fixture(
        tmp_path, [Completion(content="Tamam.")], voice_factory=broken
    )
    try:
        assert bridge.start_voice()
        events = _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
        errors = [
            event for event in events if isinstance(event, State) and event.state == "voice_error"
        ]
        assert len(errors) == 1
        assert "Ses açılamadı" in errors[0].message
        assert "synthetic-device-missing" not in errors[0].message
        # Hata iletisi "off"tan önce gelir; ekran kapanışı hatadan sonra görür.
        assert events.index(errors[0]) < next(
            index
            for index, event in enumerate(events)
            if isinstance(event, State) and event.state == "voice" and event.message == "off"
        )
        assert not bridge.voice_active
        assert bridge.submit("merhaba") is not None
        result = _wait_for(bridge, Finished, timeout=2).result
        assert result.text == "Tamam."
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_approval_carries_tool_label_and_labels_are_a_copy(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    try:
        assert bridge.labels() == {
            "external_read": ("Harici veri okuma", "Harici veri okundu"),
            "confirm_write": ("Dosya yazma", "Dosya yazıldı"),
        }
        request_id = bridge.submit("oku ve yaz")
        assert request_id is not None
        prompt = _wait_for(bridge, Approval)
        assert prompt.tool_label == "Dosya yazma"
        assert prompt.tool_name == "confirm_write"
        assert bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, False)
        _wait_for(bridge, Finished)
        copied = bridge.labels()
        copied.clear()
        assert bridge.labels()["confirm_write"] == ("Dosya yazma", "Dosya yazıldı")
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_ignore_reset_on_close_only_swallows_proactor_reset() -> None:
    from unittest.mock import MagicMock

    from artemis.channels.desktop.bridge import _ignore_reset_on_close

    loop = MagicMock()
    handle = "<Handle _ProactorBasePipeTransport._call_connection_lost(SSLError(1))>"
    _ignore_reset_on_close(loop, {"exception": ConnectionResetError(), "handle": handle})
    loop.default_exception_handler.assert_not_called()
    _ignore_reset_on_close(loop, {"exception": ConnectionResetError(), "handle": "other"})
    _ignore_reset_on_close(loop, {"exception": ValueError(), "handle": handle})
    assert loop.default_exception_handler.call_count == 2


def test_remember_site_choice_persists_and_skips_next_read(tmp_path):
    read = ToolCall(id="r", name="site_read", arguments={"url": "https://tr.wikipedia.org/x"})
    scenario = [
        Completion(tool_calls=[read]),
        Completion(
            tool_calls=[
                ToolCall(id="r2", name="site_read", arguments={"url": "https://tr.wikipedia.org/y"})
            ]
        ),
        Completion(content="Tamam."),
    ]
    bridge = _fixture(tmp_path, scenario)
    try:
        assert bridge.submit("oku") is not None
        prompt = _wait_for(bridge, Approval)
        assert prompt.site == "tr.wikipedia.org"
        assert bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, True, True)
        # İkinci okuma (aynı tur, artık lekeli) sorulmadan çalışır.
        assert _wait_for(bridge, Finished).result.stop_reason == "completed"
        stored = json.loads((tmp_path / "state" / "trusted_sites.json").read_text(encoding="utf-8"))
        assert stored == ["tr.wikipedia.org"]
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_esc_hotkey_cancels_running_turn_immediately(tmp_path, monkeypatch):
    import artemis.channels.desktop.computer_host as host_module

    started = threading.Event()
    release = threading.Event()
    pressed: list[Any] = []

    class Hangs:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            started.set()
            await asyncio.to_thread(release.wait, 5)
            return Completion(content="geç kaldı")

    class FakeHotkey:
        def __init__(self, _text: str, on_press: Any) -> None:
            pressed.append(on_press)

        def start(self) -> bool:
            return True

        def stop(self) -> None:
            pass

    monkeypatch.setattr(host_module, "GlobalHotkey", FakeHotkey)
    bridge = _fixture(tmp_path, [], provider_override=Hangs())
    try:
        request_id = bridge.submit("bekle")
        assert request_id is not None
        assert started.wait(2)
        assert bridge._runtime is not None
        host = bridge._runtime.context.services["computer_host"]
        with host.session() as (stop, _, _):
            pressed[0]()
            pressed[0]()  # Esc'e iki kez basmak durdurur (ADR 0039 ek karar)
            assert stop.is_set()
            # Model çağrısı hâlâ askıda: iptal onu beklemeden turu bitirmeli.
            events = _collect_until(
                bridge,
                lambda events: any(isinstance(event, Finished) for event in events),
                timeout=2,
            )
        finished = next(event for event in events if isinstance(event, Finished))
        assert finished.request_id == request_id
        assert finished.result.stop_reason == "cancelled"
        assert not release.is_set()
        assert bridge.cancel_active() is False  # etkin istek kalmadı
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


class MeasuredVoice(FakeVoice):
    """Bridge'in sonradan bağladığı toplayıcıya içeriksiz bir söz bildirir."""

    on_event: Any = None

    async def run(self) -> None:
        if self.on_event is not None:
            self.on_event(VoiceTimingEvent(1, None, "speech_start", 1.0))
            self.on_event(VoiceTimingEvent(
                1, None, "terminal", 2.0, outcome="rejected", reason="no_wake",
            ))
        await super().run()


@pytest.mark.parametrize("enabled", [False, True])
def test_voice_telemetry_report_is_written_only_when_enabled(tmp_path, enabled):
    created: list[FakeVoice] = []

    async def factory(runtime: Any, run_command: Any, on_state: Any) -> FakeVoice:
        fake = MeasuredVoice(run_command, on_state, None)
        created.append(fake)
        return fake

    bridge = _fixture(
        tmp_path, [], voice_factory=factory, voice=VoiceConfig(telemetry_report=enabled),
    )
    try:
        assert bridge.start_voice()
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "listening"))
        assert bridge.stop_voice()
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)
    reports = sorted((tmp_path / "state" / "voice-telemetry").glob("voice-*.json"))
    audit = tmp_path / "audit.jsonl"
    lines = audit.read_text(encoding="utf-8").splitlines() if audit.exists() else []
    records = [json.loads(line) for line in lines]
    telemetry = [row for row in records if row["event"] == "voice_telemetry"]
    if not enabled:
        assert reports == [] and telemetry == []
        assert created[0].on_event is None
        return
    assert len(reports) == 1 and telemetry[0]["written"] is True
    report = json.loads(reports[0].read_text(encoding="utf-8"))
    assert report["mode"] == "masaustu" and report["collection_complete"]
    assert report["outcomes"]["rejected"] == 1 and report["hardware"] == {"output": None}


def test_live_states_become_their_own_events(tmp_path):
    bridge = DesktopBridge(tmp_path / "unused.yaml", lambda *_a, **_k: None)
    for state in ("live:merhaba dünya", "live:unavailable:deps:eksik", "heard:merhaba"):
        bridge._on_voice_state(state)
    # Kurucu işçiyi başlatır; config yoksa Failed olayı araya girebilir (yarış). Test yalnız
    # ses durumlarının kendi olayına dönüştüğünü ölçer.
    # İşçinin kendi `stopped`/`error` durumu da araya girebilir; yalnız ses durumları sayılır.
    events = [
        (e.state, e.message)
        for e in bridge.poll_events()
        if isinstance(e, State) and e.state.startswith("voice_")
    ]
    assert events == [
        ("voice_live", "merhaba dünya"),
        ("voice_live_unavailable", "deps:eksik"),
        ("voice_heard", "merhaba"),
    ]


def _tool_events(bridge: DesktopBridge, request_id: str) -> list[Any]:
    from artemis.channels.desktop.bridge import ToolFinished

    return _collect_until(
        bridge,
        lambda events: any(
            isinstance(event, ToolFinished) and event.request_id == request_id for event in events
        ),
    )


def test_quiet_tool_submit_publishes_no_running_state_but_normal_submit_does(tmp_path):
    bridge = _fixture(tmp_path, [])
    try:
        quiet_id = bridge.submit_tool("external_read", EmptyArgs(), quiet=True)
        assert quiet_id is not None
        quiet_events = _tool_events(bridge, quiet_id)
        # Yoklama "Çalışıyor" yayınlamaz: pet ve düğmeler her yoklamada meşgule dönmez.
        assert not _has_state(quiet_events, "running", quiet_id)
        # Meşguliyet kuralı yine geçerlidir: iş bitince (finally) yeni istek alınabilir.
        loud_id = None
        deadline = time.monotonic() + 3
        while loud_id is None and time.monotonic() < deadline:
            loud_id = bridge.submit_tool("external_read", EmptyArgs())
            time.sleep(0.01)
        assert loud_id is not None and loud_id != quiet_id
        assert _has_state(_tool_events(bridge, loud_id), "running", loud_id)
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_quiet_tool_submit_still_blocks_while_another_request_is_active(tmp_path):
    bridge = _fixture(tmp_path, _tool_scenario())
    try:
        assert bridge.submit("oku ve yaz") is not None
        assert bridge.submit_tool("external_read", EmptyArgs(), quiet=True) is None
        prompt = _wait_for(bridge, Approval)
        assert bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, False)
        _wait_for(bridge, Finished)
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_overlapping_approval_is_denied_without_replacing_first(tmp_path):
    bridge = _fixture(tmp_path, [])
    request_id = "req-overlap"
    first_result: list[bool] = []
    bridge._broker.begin_request(request_id)
    thread_a = threading.Thread(
        target=lambda: first_result.append(bridge._broker.approve("tool_a", {"x": 1}))
    )
    try:
        thread_a.start()
        prompt = _wait_for(bridge, Approval, timeout=2.0)
        assert prompt.tool_name == "tool_a"
        assert bridge._broker.approve("tool_b", {"y": 2}) is False
        queued = bridge.poll_events()
        assert not any(
            isinstance(event, Approval) and event.tool_name == "tool_b" for event in queued
        )
        assert bridge.decide(request_id, prompt.turn_id, prompt.approval_id, True) is True
        thread_a.join(timeout=2.0)
        assert first_result == [True]
    finally:
        bridge._broker.invalidate()
        thread_a.join(timeout=1.0)
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_cancel_holds_lock_around_invalidate(tmp_path, monkeypatch):
    bridge = _fixture(tmp_path, [])
    orig_invalidate = bridge._broker.invalidate
    helpers: list[threading.Thread] = []

    def wrapped_invalidate() -> None:
        def helper_fn() -> None:
            with bridge._lock:
                bridge._active_request = "new"
                bridge._broker.begin_request("new")

        helper = threading.Thread(target=helper_fn)
        helpers.append(helper)
        helper.start()
        helper.join(timeout=0.5)
        orig_invalidate()

    monkeypatch.setattr(bridge._broker, "invalidate", wrapped_invalidate)
    try:
        with bridge._lock:
            bridge._active_request = "old"
            bridge._broker.begin_request("old")
        assert bridge.cancel("old") is True
        assert len(helpers) == 1
        helpers[0].join(timeout=2.0)
        assert bridge._broker.is_cancelled() is False
        assert bridge._active_request == "new"
    finally:
        monkeypatch.undo()
        with bridge._lock:
            bridge._active_request = None
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_closed_loop_submit_and_cancel_return_safely(tmp_path):
    bridge = _fixture(tmp_path, [])
    original_loop = bridge._loop
    closed_loop = asyncio.new_event_loop()
    closed_loop.close()
    try:
        bridge._loop = closed_loop
        assert bridge.submit("x") is None
        assert bridge._active_request is None
        assert bridge.cancel("anything") is False
    finally:
        bridge._loop = original_loop
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_run_tool_unexpected_exception_emits_interrupted_failed(tmp_path, monkeypatch):
    bridge = _fixture(tmp_path, [])
    try:
        assert bridge._runtime is not None

        async def boom(*_args: Any, **_kwargs: Any) -> ToolResult:
            raise KeyError("boom")

        monkeypatch.setattr(bridge._runtime.runner, "dispatch_tool", boom)
        request_id = bridge.submit_tool("external_read", EmptyArgs())
        assert request_id is not None
        failure = _wait_for(bridge, Failed, timeout=2.0)
        assert failure.request_id == request_id
        assert failure.error_type == "Interrupted"
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_start_recovers_after_unexpected_factory_error(tmp_path):
    attempts = 0
    created: list[FakeVoice] = []

    async def flaky_factory(runtime: Any, run_command: Any, on_state: Any) -> FakeVoice:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise KeyError("unexpected")
        fake = FakeVoice(run_command, on_state, None)
        created.append(fake)
        return fake

    bridge = _fixture(tmp_path, [], voice_factory=flaky_factory)
    try:
        assert bridge.start_voice() is True
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
        assert bridge.voice_active is False
        assert bridge.start_voice() is True
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "listening"))
        assert bridge.stop_voice() is True
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_abandoned_close_error_still_clears_voice_active(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    class BrokenCloseVoice(FakeVoice):
        async def close(self) -> None:
            raise RuntimeError("close failed")

    async def slow_factory(_runtime: Any, run_command: Any, on_state: Any) -> FakeVoice:
        entered.set()
        await asyncio.to_thread(release.wait, 2)
        return BrokenCloseVoice(run_command, on_state, None)

    bridge = _fixture(tmp_path, [], voice_factory=slow_factory)
    try:
        assert bridge.start_voice() is True
        assert entered.wait(2)
        assert bridge.stop_voice() is True
        release.set()
        _collect_until(bridge, lambda items: _has_state_message(items, "voice", "off"))
        assert bridge.voice_active is False
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_remember_site_oserror_does_not_break_approval(tmp_path, monkeypatch):
    from artemis.channels.desktop import bridge_events as bridge_events_module

    def fail_remember(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(bridge_events_module, "remember_site", fail_remember)
    bridge = _fixture(tmp_path, [])
    approved_result: list[bool] = []
    thread: threading.Thread | None = None
    try:
        assert bridge._runtime is not None
        bridge._runtime.gate.pending_site = "example.com"
        bridge._broker.begin_request("req-site")
        thread = threading.Thread(
            target=lambda: approved_result.append(
                bridge._broker.approve("site_read", {"url": "https://example.com"})
            )
        )
        thread.start()
        prompt = _wait_for(bridge, Approval, timeout=2.0)
        assert prompt.site == "example.com"
        assert (
            bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, True, True)
            is True
        )
        thread.join(timeout=2.0)
        assert approved_result == [True]
    finally:
        bridge._broker.invalidate()
        if thread is not None:
            thread.join(timeout=1.0)
        if bridge._runtime is not None:
            bridge._runtime.gate.pending_site = ""
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_shutdown_enforces_bound_when_active_request_ignores_cancel(tmp_path, monkeypatch):
    from artemis.channels.desktop import bridge as bridge_module

    monkeypatch.setattr(bridge_module, "SHUTDOWN_CLEANUP_SECONDS", 0.3)
    monkeypatch.setattr(bridge_module, "SHUTDOWN_EXECUTOR_SECONDS", 0.3)
    bridge = _fixture(tmp_path, [])
    entered = threading.Event()
    try:
        assert bridge._runtime is not None

        async def stuck_run(_text: str, **_kwargs: Any) -> Any:
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(bridge._runtime.runner, "run", stuck_run)
        monkeypatch.setattr(bridge._runtime.runner, "cancel_current", lambda: None)
        request_id = bridge.submit("x")
        assert request_id is not None
        _collect_until(bridge, lambda items: _has_state(items, "running", request_id))
        assert entered.wait(2)
        bridge.shutdown()
        _collect_until(bridge, lambda items: _has_state(items, "stopped"), timeout=3.0)
        assert bridge._stopped.wait(1)
    finally:
        bridge.shutdown()


def test_cleanup_task_reference_is_stored_when_cleanup_pending(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class CleanupProvider:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Completion:
            started.set()
            try:
                await asyncio.to_thread(release.wait, 2)
            except asyncio.CancelledError:
                await asyncio.to_thread(release.wait, 2)
            return Completion(content="bitti")

    bridge = _fixture(tmp_path, [], provider_override=CleanupProvider())
    try:
        request_id = bridge.submit("bekle")
        assert request_id is not None
        assert started.wait(2)
        assert bridge.cancel(request_id)
        _collect_until(bridge, lambda items: _has_state(items, "cleanup_pending", request_id))
        release.set()
        _collect_until(bridge, lambda items: _has_state(items, "ready", request_id))
        assert bridge._cleanup_task is not None
    finally:
        release.set()
        bridge.shutdown()
        assert bridge._stopped.wait(2)


async def test_complete_selection_refuses_non_router_for_local_model() -> None:
    from artemis.brain.models import Message
    from artemis.channels.desktop.bridge import _complete_selection

    class RecordingProvider:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        async def complete(
            self, messages: list[Message], tools: list[Any], *, timeout: float
        ) -> Completion:
            self.calls.append((messages, tools, timeout))
            return Completion(content="ok")

    fake = RecordingProvider()
    messages = [Message(role="user", content="merhaba")]
    with pytest.raises(RuntimeError):
        await _complete_selection(fake, messages, "yerel", 1.0)
    assert fake.calls == []
    result = await _complete_selection(fake, messages, None, 1.0)
    assert result.content == "ok" and len(fake.calls) == 1


def test_submit_tainted_requires_approval_for_side_effect_without_external_read(tmp_path):
    bridge = _fixture(
        tmp_path,
        [
            Completion(
                tool_calls=[
                    ToolCall(id="c1", name="confirm_write", arguments={"path": "tainted.txt"})
                ]
            ),
            Completion(content="Tamam."),
            Completion(
                tool_calls=[
                    ToolCall(id="c2", name="confirm_write", arguments={"path": "clean.txt"})
                ]
            ),
            Completion(content="Temiz."),
        ],
    )
    try:
        tainted_req = bridge.submit("dış öneri", tainted=True)
        assert tainted_req is not None
        approval = _wait_for(bridge, Approval, timeout=2.0)
        assert approval.request_id == tainted_req
        assert approval.tool_name == "confirm_write"
        assert TAINT_NOTICE in approval.notice
        assert bridge.decide(approval.request_id, approval.turn_id, approval.approval_id, True)
        finished = _wait_for(bridge, Finished, timeout=2.0)
        assert finished.request_id == tainted_req
        assert (tmp_path / "tainted.txt").read_text(encoding="utf-8") == "yazıldı"

        # Temiz turda SIDE_EFFECT araç onay istemeden yürür.
        clean_req = bridge.submit("temiz istek")
        assert clean_req is not None
        events = _collect_until(
            bridge,
            lambda items: any(
                isinstance(ev, Finished) and ev.request_id == clean_req for ev in items
            ),
        )
        assert not any(isinstance(ev, Approval) for ev in events)
        assert (tmp_path / "clean.txt").read_text(encoding="utf-8") == "yazıldı"

        # Genişletilmiş panel geri çağrısı suggest_tainted bayrağını Proactive olayına taşır.
        assert bridge._proactive_routine_panel(
            "Tetikleyici · t", "Gövde", "", "Özetle", "", True
        )
        proactive = _wait_for(bridge, Proactive, timeout=2.0)
        assert proactive.suggest_tainted is True
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_notify_routine_chain_tracks_background_task_reference(tmp_path: Path) -> None:
    import asyncio
    import threading

    bridge = _fixture(tmp_path, [])
    try:
        entered = threading.Event()
        release = threading.Event()

        class _FakeScheduler:
            async def notify_routine_completed(self, name: str, completed: bool) -> None:
                assert name == "sabah" and completed is True
                entered.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)

        bridge._proactive_scheduler = _FakeScheduler()  # type: ignore[assignment]
        assert bridge._post(bridge._notify_routine_chain, "sabah", True)
        assert entered.wait(2.0)
        assert len(bridge._background_tasks) == 1
        release.set()
        deadline = time.monotonic() + 2.0
        while bridge._background_tasks and time.monotonic() < deadline:
            time.sleep(0.01)
        assert bridge._background_tasks == set()
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)


def test_voice_approval_pause_and_resume_run_on_worker_event_loop_thread(
    tmp_path: Path,
) -> None:
    loop_info: dict[str, Any] = {}
    calls: list[tuple[str, int, asyncio.AbstractEventLoop | None]] = []

    class _ThreadCheckingVoice(FakeVoice):
        async def run(self) -> None:
            loop_info["ident"] = threading.get_ident()
            loop_info["loop"] = asyncio.get_running_loop()
            await super().run()

        def _record(self, action: str) -> None:
            try:
                running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            calls.append((action, threading.get_ident(), running))

        def pause_for_approval(self) -> None:
            self._record("pause")
            super().pause_for_approval()

        def resume_after_approval(self) -> None:
            self._record("resume")
            super().resume_after_approval()

    created: list[_ThreadCheckingVoice] = []

    async def factory(runtime: Any, run_command: Any, on_state: Any) -> _ThreadCheckingVoice:
        voice = _ThreadCheckingVoice(run_command, on_state, "dosyayı yaz")
        created.append(voice)
        return voice

    bridge = _fixture(tmp_path, _tool_scenario(), voice_factory=factory)
    try:
        assert bridge.start_voice()
        _collect_until(bridge, lambda items: any(isinstance(i, VoiceCommand) for i in items))
        prompt = _wait_for(bridge, Approval)
        assert bridge.decide(prompt.request_id, prompt.turn_id, prompt.approval_id, True)
        _wait_for(bridge, Finished)
        assert [action for action, _ident, _loop in calls] == ["pause", "resume"]
        for _action, ident, running in calls:
            assert ident == loop_info["ident"]
            assert running is loop_info["loop"]
    finally:
        bridge.shutdown()
        assert bridge._stopped.wait(2)

