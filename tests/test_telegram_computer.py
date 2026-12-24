"""Telegram'dan bilgisayar kullanımı (ADR 0053): kip, /dur, ekran kilidi, kare gizliliği.

Ağ yalnız loopback sahte Telegram sunucusudur; ekran, fare ve görsel model sahtedir, Esc
kısayolu kaydı yamalıdır. Gerçek token, bot, ekran ya da girdi yoktur.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from telegram_fake import (
    CHAT_ID,
    FAKE_TOKEN,
    Harness,
    build_harness,
    everything_sent,
    method_bodies,
    sent_bodies,
)
from test_telegram import answer, approval_requests, call, registry_with, scripted

import artemis.channels.desktop.computer_host as host_module
from artemis.brain.models import Completion, Message
from artemis.channels.desktop.computer_host import ComputerHost
from artemis.channels.runtime import Runtime
from artemis.channels.telegram.api import TelegramError
from artemis.channels.telegram.channel import TelegramChannel
from artemis.channels.telegram.frames import FrameSender
from artemis.computer.session import SCREEN_LOCK, ScreenBusyError
from artemis.config.settings import ComputerUseConfig, ModelConfig, PerceptionConfig
from artemis.tools.plugins.computer import ComputerUse
from artemis.tools.plugins.filesystem import ReadFile
from tests.test_computer_session import DONE, YES, FakeBackend, ScriptedVision, click

Mode = Literal["accept", "auto"]
GOAL = "Not Defteri'ni aç"


class _NoHotkey:
    def __init__(self, text: str, on_press: Callable[[], None]) -> None:
        pass

    def start(self) -> bool:
        return True

    def stop(self) -> None:
        pass


@pytest.fixture(autouse=True)
def no_real_hotkey(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_module, "GlobalHotkey", _NoHotkey)


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Harness]]:
    built: list[Harness] = []

    def factory(
        *, mode: Mode = "accept", allow_cloud: bool = True, flag: bool = True
    ) -> Harness:
        harness = build_harness(
            tmp_path / f"case-{len(built)}",
            monkeypatch,
            send_computer_screenshot=flag,
            models={
                "vision": ModelConfig(
                    provider="ollama", model="vision-1", input_per_million=0, output_per_million=0
                )
            },
            computer_use=ComputerUseConfig(observation="screen",
                enabled=True, model="vision", step_delay_seconds=0, mode=mode
            ),
            perception=PerceptionConfig(allow_cloud_screen=allow_cloud),
        )
        built.append(harness)
        return harness

    yield factory
    for harness in built:
        harness.close()
    assert not SCREEN_LOCK.locked()  # hiçbir test ekran kilidini sızdırmamalı


def write_mode(harness: Harness, mode: str) -> Path:
    """Panelin yazdığı config: kip her turdan önce buradan okunur."""
    path = harness.root / "config.yaml"
    path.write_text(
        yaml.safe_dump({
            "workspace": str(harness.workspace),
            "state_dir": str(harness.root / "state"),
            "audit_path": str(harness.audit_path),
            "models": {"vision": {"provider": "ollama", "model": "vision-1",
                                  "input_per_million": 0, "output_per_million": 0}},
            "computer_use": {"enabled": True, "model": "vision", "mode": mode},
            # Diskte açık: kapalı bayrağı sınayan testler bellekteki kapıyı ölçer.
            "telegram": {"send_computer_screenshot": True},
            "perception": {"allow_cloud_screen": True},
        }),
        encoding="utf-8",
    )
    return path


def build(
    harness: Harness,
    main: Completion | None = None,
    *,
    mode: Mode = "accept",
    vision: ScriptedVision | None = None,
    extra: tuple[Any, ...] = (),
    replies: tuple[Completion, ...] | None = None,
) -> tuple[TelegramChannel, Runtime, FakeBackend, ScriptedVision]:
    script = replies or (call("computer_use", "c1", goal=GOAL), answer("İş bitti."))
    channel, runtime = harness.channel(scripted(*script), registry_with(ComputerUse, *extra))
    backend, vision = FakeBackend(), vision or ScriptedVision(click(), DONE, YES)
    runtime.context.services["computer_backend"] = backend
    runtime.context.services["computer_provider"] = vision
    channel.enable_computer_use(write_mode(harness, mode))
    return channel, runtime, backend, vision


def say(text: str) -> dict[str, Any]:
    from telegram_fake import make_message

    return make_message(1, text, date=int(time.time()))


def photos(harness: Harness) -> list[dict[str, Any]]:
    return method_bodies(harness.fake, "sendPhoto")


def audit_photos(harness: Harness) -> list[dict[str, Any]]:
    return [
        event
        for event in harness.audit_events()
        if event["event"] == "telegram_out" and event.get("kind") == "photo"
    ]


# Kip: masaüstüyle aynı ----------------------------------------------------------------------


async def test_auto_mode_runs_without_asking_and_sends_last_frame(make) -> None:
    harness = make(mode="auto")
    channel, _, backend, _ = build(harness, mode="auto")

    await channel.handle_update(say("not defterini aç"))

    assert approval_requests(harness.fake) == []  # düğme sorulmadı
    assert backend.calls  # tıklama gerçekten uygulandı (sahte arka uçta)
    texts = [b["text"] for b in sent_bodies(harness.fake)]
    assert len(texts) == 2 and "/iptal" in texts[0] and texts[1] == "İş bitti."
    assert len(photos(harness)) == 1
    assert photos(harness)[0]["photo_is_png"] is True and photos(harness)[0]["chat_id"] == CHAT_ID
    assert harness.fake.photos[0].startswith(b"\x89PNG")
    events = [e["event"] for e in harness.audit_events()]
    assert "approval" not in events  # temiz turda kapı SIDE_EFFECT'i sormaz (mevcut davranış)


async def test_accept_mode_asks_with_telegram_buttons_not_the_desktop(make) -> None:
    harness = make(mode="accept")
    channel, _, backend, _ = build(harness, mode="accept")
    harness.fake.queue_press("ok")

    await channel.handle_update(say("not defterini aç"))

    asked = approval_requests(harness.fake)
    assert len(asked) == 1 and "computer_use" in asked[0]["text"]
    assert backend.calls


async def test_denied_start_never_touches_the_screen(make) -> None:
    harness = make(mode="accept")
    channel, _, backend, _ = build(harness, mode="accept")
    harness.fake.queue_press("no")

    await channel.handle_update(say("not defterini aç"))

    assert backend.captures == 0 and backend.calls == []
    assert photos(harness) == []


async def test_step_approval_withheld_when_cloud_screen_disabled(
    make: Callable[..., Harness],
) -> None:
    harness = make(mode="accept", allow_cloud=False)
    vision = ScriptedVision(
        click(sensitive=True, reason="Ekrandaki gizli metin: KASA-9912"), DONE, YES
    )
    channel, _, backend, _ = build(harness, mode="accept", vision=vision)
    harness.audit.on_record = channel.observe
    harness.fake.queue_press("ok")
    harness.fake.queue_press("ok")

    await channel.handle_update(say("not defterini aç"))

    asked = approval_requests(harness.fake)
    assert len(asked) == 1 and "computer_use" in asked[0]["text"]
    assert "KASA-9912" not in everything_sent(harness.fake)
    assert backend.calls == []
    withheld = [e for e in harness.audit_events() if e["event"] == "approval_withheld"]
    assert [(e["tool"], e["reason"]) for e in withheld] == [
        ("computer_action", "private_screen")
    ]


async def test_step_approval_allowed_when_cloud_screen_enabled(
    make: Callable[..., Harness],
) -> None:
    harness = make(mode="accept", allow_cloud=True)
    vision = ScriptedVision(click(sensitive=True, reason="Gönder düğmesi"), DONE, YES)
    channel, _, backend, _ = build(harness, mode="accept", vision=vision)
    harness.audit.on_record = channel.observe
    harness.fake.queue_press("ok")
    harness.fake.queue_press("ok")

    await channel.handle_update(say("not defterini aç"))

    asked = approval_requests(harness.fake)
    assert len(asked) == 2
    assert "computer_use" in asked[0]["text"] and "computer_action" in asked[1]["text"]
    assert backend.calls
    assert [e for e in harness.audit_events() if e["event"] == "approval_withheld"] == []


def test_mode_is_reread_from_config_each_turn_and_fails_closed(make) -> None:
    harness = make(mode="auto")
    channel, runtime, _, _ = build(harness, mode="auto")
    path = harness.root / "config.yaml"

    channel._sync_computer_mode(runtime)
    assert runtime.context.settings.computer_use.mode == "auto"
    write_mode(harness, "accept")  # kullanıcı panelden oto onayı kapattı
    channel._sync_computer_mode(runtime)
    assert runtime.context.settings.computer_use.mode == "accept"
    write_mode(harness, "auto")
    channel._sync_computer_mode(runtime)
    assert runtime.context.settings.computer_use.mode == "auto"
    path.write_text("computer_use: [bozuk", encoding="utf-8")  # okunamaz => sor
    channel._sync_computer_mode(runtime)
    assert runtime.context.settings.computer_use.mode == "accept"


# /dur ---------------------------------------------------------------------------------------


class StopMidSession(ScriptedVision):
    """İlk model çağrısında yetkili/yetkisiz bir /dur kuyruğa koyar ve yoklamayı bekler."""

    def __init__(self, harness: Harness, *contents: str, **options: Any) -> None:
        super().__init__(*contents)
        self.harness, self.options = harness, options

    async def complete(
        self, messages: list[Message], tools: list[Any], *, timeout: float
    ) -> Completion:
        if not self.seen:
            self.harness.fake.queue_message("/dur", **self.options)
            await asyncio.sleep(0.6)  # yoklama aralığı küçük; /dur duyulur
        return await super().complete(messages, tools, timeout=timeout)


async def test_dur_stops_the_session_before_the_next_action(make) -> None:
    harness = make(mode="auto")
    vision = StopMidSession(harness, click(), DONE, YES)
    channel, _, backend, _ = build(harness, mode="auto", vision=vision)
    channel._stop_poll_seconds = 0.02

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls == []  # durdurma, bekleyen tıklamadan önce geldi
    texts = [b["text"] for b in sent_bodies(harness.fake)]
    assert any("durduruluyor" in t for t in texts)
    ends = [e for e in harness.audit_events() if e["event"] == "computer_session_end"]
    assert ends and ends[-1]["reason"] == "stopped"
    assert not SCREEN_LOCK.locked()


async def test_dur_from_a_stranger_is_ignored(make) -> None:
    harness = make(mode="auto")
    vision = StopMidSession(harness, click(), DONE, YES, from_id=999, chat_id=999)
    channel, _, backend, _ = build(harness, mode="auto", vision=vision)
    channel._stop_poll_seconds = 0.02

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls  # oturum durmadı
    assert not any("durduruluyor" in b["text"] for b in sent_bodies(harness.fake))


async def test_dur_while_approval_is_pending_denies_and_stops(make) -> None:
    harness = make(mode="accept")
    channel, runtime, backend, _ = build(harness, mode="accept")
    harness.fake.queue_message("/dur")  # onay sorulurken gelir

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls == []
    edits = method_bodies(harness.fake, "editMessageText")
    assert edits and "Durduruldu" in edits[-1]["text"]


async def test_dur_without_a_session_says_so(make) -> None:
    harness = make(mode="auto")
    channel, _, _, _ = build(harness, mode="auto")

    await channel.handle_update(say("/dur"))

    texts = [b["text"] for b in sent_bodies(harness.fake)]
    assert texts == ["Çalışan bir bilgisayar kullanımı oturumu yok."]


async def test_dur_is_not_run_in_a_group(make) -> None:
    harness = make(mode="auto")
    channel, _, _, _ = build(harness, mode="auto")
    from telegram_fake import make_message

    await channel.handle_update(
        make_message(1, "/dur", chat_type="group", date=int(time.time()))
    )
    assert sent_bodies(harness.fake) == []


# Ortak ekran kilidi -------------------------------------------------------------------------


def test_two_hosts_never_hold_the_screen_together() -> None:
    desktop = ComputerHost(lambda *_: True, lambda _: None)
    telegram = ComputerHost(lambda *_: True, lambda _: None)
    with desktop.session():
        with pytest.raises(ScreenBusyError), telegram.session():
            pass
        assert not telegram.active
    with telegram.session():  # bitince diğeri alabilir
        assert telegram.active and not desktop.active


async def test_second_session_gets_a_clear_refusal_not_a_crash(make) -> None:
    harness = make(mode="auto")
    channel, _, backend, vision = build(harness, mode="auto")
    desktop = ComputerHost(lambda *_: True, lambda _: None)

    with desktop.session():  # masaüstü oturumu sürerken Telegram'dan istek
        await channel.handle_update(say("not defterini aç"))

    assert backend.captures == 0 and vision.seen == []
    assert photos(harness) == []
    results = [e for e in harness.audit_events() if e["event"] == "tool_result"]
    assert any("ekranı kullanıyor" in str(e) for e in results)


# Ekran karesi gizliliği ---------------------------------------------------------------------


async def test_flag_off_keeps_no_frame_and_sends_no_photo(make) -> None:
    harness = make(mode="auto", flag=False)
    channel, runtime, _, _ = build(harness, mode="auto")

    await channel.handle_update(say("not defterini aç"))

    assert photos(harness) == [] and audit_photos(harness) == []
    assert "computer_frame_sink" not in runtime.context.services
    assert channel._frame_sender._queue is None


async def test_private_history_blocks_the_photo(make) -> None:
    harness = make(mode="auto")
    (harness.workspace / "kaynak.txt").write_text("GIZLI-ICERIK-7731", encoding="utf-8")
    replies = (
        call("read_file", "r1", path="kaynak.txt"),
        call("computer_use", "c1", goal=GOAL),
        answer("Tamam."),
    )
    channel, _, backend, _ = build(harness, mode="auto", extra=(ReadFile,), replies=replies)

    await channel.handle_update(say("dosyayı oku sonra not defterini aç"))

    assert backend.calls  # oturum çalıştı, kare üretildi
    assert photos(harness) == [] and audit_photos(harness) == []
    assert harness.fake.photos == []


async def test_cloud_screen_off_blocks_the_photo(make) -> None:
    harness = make(mode="auto", allow_cloud=False)
    channel, _, backend, _ = build(harness, mode="auto")

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls  # oturum çalıştı, kapı kareyi tuttu
    assert photos(harness) == []


@pytest.mark.parametrize(
    ("live", "allowed"),
    [
        ("{}", True),
        ("{work_profile: private}", False),
        ("{telegram: {send_computer_screenshot: false}}", False),
        ("{perception: {allow_cloud_screen: false}}", False),
        ("work_profile: [", False),  # okunamayan config izin sayılmaz
    ],
)
def test_frame_gate_rereads_config_mid_turn(make, live: str, allowed: bool) -> None:
    """Tur ortasında izin kapanınca ya da Gizli'ye geçilince kare gönderimi kesilir."""
    harness = make(mode="auto", allow_cloud=True)
    channel, _, _, _ = build(harness, mode="auto")
    channel._config_path = config = harness.root / "canli.yaml"
    base = {
        "work_profile": "work",
        "telegram": {"send_computer_screenshot": True},
        "perception": {"allow_cloud_screen": True},
    }
    try:
        text = yaml.safe_dump(base | yaml.safe_load(live))
    except yaml.YAMLError:
        text = live
    config.write_text(text, encoding="utf-8")

    assert channel._can_send_current_frame() is allowed


async def test_unfinished_upload_never_continues_in_the_next_turn() -> None:
    """Süre dolunca yalnız yoldaki kare biter; kalan monitörler sonraki turda da gitmez."""
    started, release, sent = threading.Event(), threading.Event(), []

    def upload(frame: bytes) -> None:
        started.set()
        release.wait(timeout=3.0)
        sent.append(frame)

    sender = FrameSender(
        can_send=lambda: True, upload=upload, stop_flag=threading.Event(), drain_seconds=0.05
    )
    sender.reset_turn(enabled=True)
    sender.enqueue((b"bir", b"iki"))
    assert await asyncio.to_thread(started.wait, 3.0)
    await sender.finish_turn(drain=True)
    sender.reset_turn(enabled=True)
    release.set()
    await asyncio.sleep(0.1)
    await sender.finish_turn(drain=True)

    assert sent == [b"bir"]


async def test_every_monitor_is_sent_as_its_own_photo(make) -> None:
    harness = make(mode="auto")
    channel, runtime, backend, _ = build(harness, mode="auto")
    backend.monitor_rects = [(0, 0, 8, 4), (8, 0, 8, 4)]

    await channel.handle_update(say("not defterini aç"))

    assert len(photos(harness)) == 2  # yalnız ilk ekran değil, ikisi de
    assert all(photo.startswith(b"\x89PNG") for photo in harness.fake.photos)
    assert channel._frame_sender._queue is None


async def test_photo_audit_has_no_image_bytes_and_frame_is_dropped(make) -> None:
    harness = make(mode="auto")
    channel, _, _, _ = build(harness, mode="auto")

    await channel.handle_update(say("not defterini aç"))

    events = audit_photos(harness)
    assert len(events) == 1 and events[0]["ok"] is True and events[0]["text"] == ""
    assert "photo" not in events[0] and "PNG" not in harness.audit_text()
    assert channel._frame_sender._queue is None
    assert not list(harness.root.rglob("*.png"))  # diske hiç yazılmadı


# Telegram istemcisi: send_photo ----------------------------------------------------------


def test_send_photo_is_multipart_and_audited_without_bytes(make) -> None:
    harness = make()
    client = harness.client()
    png = b"\x89PNG\r\n" + bytes(range(256))

    client.send_photo(CHAT_ID, png, kind="photo")

    assert harness.fake.photos == [png]
    body = photos(harness)[0]
    assert body == {"chat_id": CHAT_ID, "photo_len": len(png), "photo_is_png": True}
    out = audit_photos(harness)
    assert out[0]["method"] == "sendPhoto" and out[0]["ok"] is True and out[0]["text"] == ""
    assert FAKE_TOKEN not in harness.audit_text()


def test_send_photo_failure_is_audited_and_raised(make) -> None:
    harness = make()
    harness.fake.fail("sendPhoto", status=500)
    with pytest.raises(TelegramError):
        harness.client().send_photo(CHAT_ID, b"\x89PNG", kind="photo")
    out = audit_photos(harness)
    assert out[0]["ok"] is False and FAKE_TOKEN not in harness.audit_text()


# Gömülü / CLI -------------------------------------------------------------------------------


@pytest.mark.parametrize("embedded", [True, False])
async def test_only_embedded_mode_gets_the_computer_host(make, embedded: bool) -> None:
    from artemis.channels.runtime import create_runtime
    from artemis.channels.telegram.channel import serve_telegram

    harness = make()
    path = write_mode(harness, "auto")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["telegram"] = {
        "chat_id": CHAT_ID, "api_base": harness.fake.api_base, "poll_timeout_seconds": 0,
    }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    seen: list[Runtime] = []

    def factory(config_path: Path, approve: Any, *, settings: Any, audit: Any) -> Runtime:
        runtime = create_runtime(
            config_path, approve, provider=scripted(), registry=registry_with(ComputerUse),
            audit=audit, settings=settings, with_code_agent=False,
        )
        seen.append(runtime)
        return runtime

    stop = asyncio.Event()
    task = asyncio.create_task(serve_telegram(
        path, stop, embedded=embedded, status=lambda _t: None, runtime_factory=factory,
    ))
    for _ in range(500):
        if any("kanalı açık" in b["text"] for b in sent_bodies(harness.fake)) or task.done():
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(task, 10)

    assert seen and ("computer_host" in seen[0].context.services) is embedded


# Adım başına ekran karesi ve /iptal ----------------------------------------------------------


class ChangingBackend(FakeBackend):
    """Her yakalamada sıradaki piksel dolgusunu döndürür (ardışık tekrar sınaması için)."""

    def __init__(self, fills: list[int]) -> None:
        super().__init__()
        self._fills = list(fills)

    def capture(
        self, left: int, top: int, width: int, height: int
    ) -> tuple[bytes, int, int]:
        self.captures += 1
        self.captured_rects.append((left, top, width, height))
        fill = self._fills[min(self.captures - 1, len(self._fills) - 1)]
        return bytes([fill]) * (width * height * 4), width, height


async def test_per_step_screenshots_dedup_identical_and_no_double_final(make) -> None:
    harness = make(mode="auto")
    vision = ScriptedVision(click(2, 1), click(4, 2), DONE, YES)
    channel, runtime, _, _ = build(harness, mode="auto", vision=vision)
    # 1. adım A, 2. adım B, 3. adım yine B (tekrar atlanır), doğrulama yine B (son kare iki kez yok)
    backend = ChangingBackend([10, 90, 90, 90])
    runtime.context.services["computer_backend"] = backend

    await channel.handle_update(say("iki adım yap"))

    assert len(backend.calls) == 2
    assert len(photos(harness)) == 2
    assert len(harness.fake.photos) == 2
    assert harness.fake.photos[0] != harness.fake.photos[1]
    assert channel._frame_sender._queue is None


async def test_failed_step_screenshot_upload_is_ignored(make) -> None:
    harness = make(mode="auto")
    harness.fake.fail("sendPhoto", status=500)
    vision = ScriptedVision(click(), DONE, YES)
    channel, runtime, _, _ = build(harness, mode="auto", vision=vision)
    backend = ChangingBackend([10, 80, 120])
    runtime.context.services["computer_backend"] = backend

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls
    assert any(b["text"] == "İş bitti." for b in sent_bodies(harness.fake))
    out = audit_photos(harness)
    assert len(out) >= 2 and all(ev["ok"] is False for ev in out)


async def test_slow_upload_does_not_stall_computer_session(make) -> None:
    harness = make(mode="auto")
    upload_started = threading.Event()
    release_upload = threading.Event()
    step2_saw_upload_blocked = False

    class CheckNonBlockingVision(ScriptedVision):
        async def complete(
            self, messages: list[Message], tools: list[Any], *, timeout: float
        ) -> Completion:
            nonlocal step2_saw_upload_blocked
            if len(self.seen) == 1:
                for _ in range(50):
                    if upload_started.is_set():
                        break
                    await asyncio.sleep(0.01)
                # 1. adım fotoğrafı hâlâ yüklenirken 2. adım gecikmeden başladı.
                step2_saw_upload_blocked = (
                    upload_started.is_set() and not release_upload.is_set()
                )
            return await super().complete(messages, tools, timeout=timeout)

    vision = CheckNonBlockingVision(click(), DONE, YES)
    channel, runtime, _, _ = build(harness, mode="auto", vision=vision)
    backend = ChangingBackend([15, 75, 135])
    runtime.context.services["computer_backend"] = backend
    real_send_photo = channel.client.send_photo

    def slow_send_photo(chat_id: int, png: bytes, *, kind: str) -> None:
        if not upload_started.is_set():
            upload_started.set()
            release_upload.wait(timeout=3.0)
        real_send_photo(chat_id, png, kind=kind)

    channel.client.send_photo = slow_send_photo  # type: ignore[method-assign]
    channel._frame_sender.drain_seconds = 0.05
    try:
        await channel.handle_update(say("not defterini aç"))
    finally:
        release_upload.set()

    assert backend.calls
    assert step2_saw_upload_blocked is True
    assert any(b["text"] == "İş bitti." for b in sent_bodies(harness.fake))


async def test_standalone_channel_sends_per_step_screenshots_and_honors_gates(make) -> None:
    from pydantic import BaseModel, ConfigDict

    from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult

    class _NoArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")

    class _EmitFramesTool(BaseTool):
        name = "emit_frames_test"
        label = "Kare testi"
        done_label = "Kare testi bitti"
        description = "Test kareleri üretir."
        args_model = _NoArgs
        risk = Risk.READ_ONLY

        async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
            sink = context.services.get("computer_frame_sink")
            if callable(sink):
                sink((b"\x89PNG-step-1",))
                sink((b"\x89PNG-step-1",))  # ardışık özdeş -> atlanır
                sink((b"\x89PNG-step-2",))
            return ToolResult(success=True, status="ok", message="ok")

    harness = make(mode="auto", allow_cloud=True, flag=True)
    script = (call("emit_frames_test", "e1"), answer("Tamam."))
    channel, _ = harness.channel(scripted(*script), registry_with(_EmitFramesTool))
    assert channel.computer_host is None  # bağımsız kanal

    await channel.handle_update(say("kare gönder"))

    assert harness.fake.photos == [b"\x89PNG-step-1", b"\x89PNG-step-2"]
    assert channel._frame_sender._queue is None

    blocked = make(mode="auto", allow_cloud=False, flag=True)
    channel_blocked, _ = blocked.channel(scripted(*script), registry_with(_EmitFramesTool))
    await channel_blocked.handle_update(say("kare gönder"))
    assert photos(blocked) == []


async def test_iptal_alias_stops_session_approval_idle_and_is_in_help(make) -> None:
    harness = make(mode="auto")

    class IptalMidSession(ScriptedVision):
        async def complete(
            self, messages: list[Message], tools: list[Any], *, timeout: float
        ) -> Completion:
            if not self.seen:
                harness.fake.queue_message("/iptal")
                await asyncio.sleep(0.6)
            return await super().complete(messages, tools, timeout=timeout)

    channel, _, backend, _ = build(
        harness, mode="auto", vision=IptalMidSession(click(), DONE, YES)
    )
    channel._stop_poll_seconds = 0.02

    await channel.handle_update(say("not defterini aç"))

    assert backend.calls == []
    texts = [b["text"] for b in sent_bodies(harness.fake)]
    assert any("/iptal" in text for text in texts)
    assert any("durduruluyor" in text for text in texts)
    ends = [e for e in harness.audit_events() if e["event"] == "computer_session_end"]
    assert ends and ends[-1]["reason"] == "stopped"

    # Onay beklerken /iptal
    accept_harness = make(mode="accept")
    accept_channel, _, accept_backend, _ = build(accept_harness, mode="accept")
    accept_harness.fake.queue_message("/iptal")
    await accept_channel.handle_update(say("not defterini aç"))
    assert accept_backend.calls == []
    edits = method_bodies(accept_harness.fake, "editMessageText")
    assert edits and "Durduruldu" in edits[-1]["text"]

    # Oturum yokken /iptal ve yardım metni
    idle_harness = make(mode="auto")
    idle_channel, _, _, _ = build(idle_harness, mode="auto")
    await idle_channel.handle_update(say("/iptal"))
    await idle_channel.handle_update(say("/yardim"))
    idle_texts = [b["text"] for b in sent_bodies(idle_harness.fake)]
    assert idle_texts[0] == "Çalışan bir bilgisayar kullanımı oturumu yok."
    assert "/dur" in idle_texts[1] and "/iptal" in idle_texts[1]


async def test_cancel_is_picked_up_while_screenshot_is_uploading(make) -> None:
    harness = make(mode="auto")
    upload_started = threading.Event()
    release_upload = threading.Event()
    cancelled_during_upload = False

    class WaitForCancelVision(ScriptedVision):
        async def complete(
            self, messages: list[Message], tools: list[Any], *, timeout: float
        ) -> Completion:
            nonlocal cancelled_during_upload
            for _ in range(100):
                if upload_started.is_set():
                    break
                await asyncio.sleep(0.01)
            harness.fake.queue_message("/iptal")
            # İptal bu çağrıyı da keser; sonuç finally içinde kaydedilir.
            try:
                for _ in range(100):
                    if channel._frame_sender.cancelled:
                        break
                    await asyncio.sleep(0.02)
            finally:
                cancelled_during_upload = (
                    channel._frame_sender.cancelled and not release_upload.is_set()
                )
            return await super().complete(messages, tools, timeout=timeout)

    channel, runtime, _, _ = build(
        harness, mode="auto", vision=WaitForCancelVision(click(), DONE, YES)
    )
    backend = ChangingBackend([20, 80, 140])
    runtime.context.services["computer_backend"] = backend
    channel._stop_poll_seconds = 0.02
    real_send_photo = channel.client.send_photo

    def blocked_send_photo(chat_id: int, png: bytes, *, kind: str) -> None:
        upload_started.set()
        release_upload.wait(timeout=3.0)
        real_send_photo(chat_id, png, kind=kind)

    channel.client.send_photo = blocked_send_photo  # type: ignore[method-assign]
    try:
        await channel.handle_update(say("not defterini aç"))
    finally:
        release_upload.set()

    assert cancelled_during_upload is True
    assert backend.calls == []
    ends = [e for e in harness.audit_events() if e["event"] == "computer_session_end"]
    assert ends and ends[-1]["reason"] == "stopped"


def test_step_frame_is_not_sent_after_private_data_in_the_same_turn(
    make: Callable[..., Harness],
) -> None:
    channel, runtime, *_ = build(make())
    runtime.context.turn_private = True
    assert not channel._can_send_current_frame()
    runtime.context.turn_private = False
    assert channel._can_send_current_frame()
