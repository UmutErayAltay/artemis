"""Bilgisayar kullanımı oturum döngüsü (ADR 0039): yalnız sahte arka uç/sağlayıcı/onay.

Gerçek fare, klavye, ekran ya da `artemis.computer.windows` girdi işlevleri hiç çağrılmaz.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from artemis.brain.models import Completion, Message, Usage
from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS
from artemis.computer.actions import action_schema
from artemis.computer.session import ComputerSession, SessionMemory, SessionResult, StepRecord
from artemis.config.settings import ComputerUseConfig

OWN_PID = 4242
TYPED_TEXT = "yazilan-ornek-metin-123"  # denetime sızmaması gereken yazılan metin


class FakeBackend:
    def __init__(
        self,
        size: tuple[int, int] = (8, 4),
        foreground: tuple[str, int] = ("C:\\Program Files\\App\\app.exe", 100),
        monitor_rects: list[tuple[int, int, int, int]] | None = None,
    ) -> None:
        self.size = size
        self.foreground = foreground
        self.monitor_rects = (
            monitor_rects
            if monitor_rects is not None
            else [(0, 0, size[0], size[1])]
        )
        self.at: tuple[str, int] | None = None  # None: noktadaki pencere = ön plan
        self.calls: list[tuple[Any, ...]] = []
        self.captured_rects: list[tuple[int, int, int, int]] = []
        self.captures = 0
        self.fail: Exception | None = None
        self.window: tuple[int, tuple[int, int, int, int]] = (7, (0, 0, size[0], size[1]))
        self.window_error: Exception | None = None
        self.window_rects: dict[int, tuple[int, int, int, int]] = {}
        # Noktadaki pencerenin kimliği; ön plan penceresinden bağımsızdır (onay penceresi odağı
        # alınca tıklanacak pencere değişmez).
        self.point_window = 7
        # Yazımda her karakterden sonra çağrılır (karakter, o ana dek gönderilen sayı).
        self.on_char: Callable[[str, int], None] | None = None
        # UIA yanıtı: True/False/None (okunamadı); sorulan metinler kaydedilir.
        self.uia: bool | None = None
        self.uia_asked: list[str] = []
        self.focus_name: str | None = None

    def focused_value_contains(self, expected: str, timeout: float) -> bool | None:
        self.uia_asked.append(expected)
        return self.uia

    def focused_name(self, timeout: float) -> str | None:
        return self.focus_name

    def monitors(self) -> list[tuple[int, int, int, int]]:
        return list(self.monitor_rects)

    def capture(
        self, left: int, top: int, width: int, height: int
    ) -> tuple[bytes, int, int]:
        self.captures += 1
        self.captured_rects.append((left, top, width, height))
        return bytes(width * height * 4), width, height

    def foreground_process(self) -> tuple[str, int]:
        return self.foreground

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        if self.window_error is not None:
            raise self.window_error
        return self.window

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        if self.window_error is not None:
            raise self.window_error
        if hwnd in self.window_rects:
            return self.window_rects[hwnd]
        if hwnd == self.window[0]:
            return self.window[1]
        return (0, 0, self.size[0], self.size[1])

    def process_at(self, x: int, y: int) -> tuple[str, int]:
        return self.at if self.at is not None else self.foreground

    def window_at(self, x: int, y: int) -> int:
        if self.window_error is not None:
            raise self.window_error
        return self.point_window

    def _record(self, *call: Any) -> None:
        if self.fail is not None:
            raise self.fail
        self.calls.append(call)

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        self._record("click", x, y, button, double)

    def scroll(self, x: int, y: int, notches: int) -> None:
        self._record("scroll", x, y, notches)

    def type_text(self, text: str, should_continue: Callable[[], bool]) -> int:
        # Gerçek arka uç gibi her kod noktasından önce sorar; gönderilen kısım kaydedilir.
        sent = ""
        for char in text:
            if not should_continue():
                break
            sent += char
            if self.on_char is not None:
                self.on_char(char, len(sent))
        if sent:
            self._record("type", sent)
        return len(sent)

    def press_keys(self, keys: tuple[str, ...]) -> None:
        self._record("keys", keys)


class ScriptedVision:
    def __init__(self, *contents: str) -> None:
        self.contents = list(contents)
        self.seen: list[list[Message]] = []
        self.timeouts: list[float] = []
        # Model beklenirken ekranın değişmesini simüle eder (çağrı numarası 1'den başlar).
        self.on_call: Callable[[int], None] | None = None

    async def complete(self, messages: list[Message], tools: list[Any], *, timeout: float):
        self.seen.append(list(messages))
        if self.on_call is not None:
            self.on_call(len(self.seen))
        self.timeouts.append(timeout)
        # Betik biterse son yanıt tekrarlanır (sınır testleri için).
        content = self.contents.pop(0) if len(self.contents) > 1 else self.contents[0]
        return Completion(content=content)


class Audit:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def named(self, event: str) -> list[dict[str, Any]]:
        return [fields for name, fields in self.events if name == event]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def act(**fields: Any) -> str:
    fields.setdefault("reason", "deneme")
    return json.dumps(fields)


def click(x: int = 2, y: int = 1, **extra: Any) -> str:
    return act(type="click", x=x, y=y, **extra)


DONE = act(type="done", text="Bitti.")
YES = json.dumps({"verified": True, "evidence": "Hedef ekranda görünüyor."})
NO = json.dumps({"verified": False, "evidence": "Hedef ekranda görünmüyor."})


class Env:
    def __init__(
        self,
        *contents: str,
        backend: FakeBackend | None = None,
        approve_result: bool = True,
        config: ComputerUseConfig | None = None,
        deadline: float | None = None,
        esc_after_step: bool = False,
        mode: Callable[[], str] | None = None,
        relative_coords: bool = False,
    ) -> None:
        self.relative_coords = relative_coords
        self.esc_after_step = esc_after_step
        self.on_approve: Callable[[], None] | None = None
        self.mode = mode
        self.backend = backend or FakeBackend()
        self.provider = ScriptedVision(*contents)
        self.audit = Audit()
        self.clock = Clock()
        self.stop = threading.Event()
        self.steps: list[str] = []
        self.approvals: list[tuple[str, dict[str, Any]]] = []
        self.approve_result = approve_result
        self.deadline = deadline
        self.config = config or ComputerUseConfig(observation="screen",
            enabled=True, model="m", step_delay_seconds=0.6
        )

    def _approve(self, name: str, arguments: dict[str, Any]) -> bool:
        self.approvals.append((name, arguments))
        if self.on_approve is not None:
            self.on_approve()
        return self.approve_result

    def _on_step(self, text: str) -> None:
        self.steps.append(text)
        if self.esc_after_step:
            self.stop.set()  # Esc'e basılmış gibi

    async def run(
        self, goal: str = "bir şey yap", memory: SessionMemory | None = None
    ) -> SessionResult:
        session = ComputerSession(
            memory=memory,
            relative_coords=self.relative_coords,
            provider=self.provider,
            backend=self.backend,
            approve=self._approve,
            audit=self.audit,
            config=self.config,
            own_pid=OWN_PID,
            stop=self.stop,
            on_step=self._on_step,
            provider_timeout=15.0,
            mode=self.mode,
            clock=self.clock,
            sleep=self.clock.sleep,
        )
        return await session.run(goal, "t1", self.deadline)


async def test_done_ends_without_input() -> None:
    env = Env(DONE, YES)
    result = await env.run()
    evidence = "Hedef ekranda görünüyor. | OS: doğrulanamadı"
    assert result == SessionResult("done", "Bitti.", 0, True, evidence)
    assert env.backend.calls == []
    assert env.audit.named("computer_session_end") == [
        {
            "turn_id": "t1",
            "reason": "done",
            "steps": 0,
            "observe_ms": 0,
            "model_ms": 0,
            "act_ms": 0,
            "settle_ms": 0,
            "prompt_tokens": 0,
            "output_tokens": 0,
        }
    ]


async def test_ask_user_returns_question() -> None:
    env = Env(act(type="ask_user", text="Hangi hesap?"))
    result = await env.run()
    assert (result.reason, result.summary) == ("ask_user", "Hangi hesap?")


async def test_click_then_done_sends_only_latest_image_on_user_message() -> None:
    env = Env(click(button="right", double=True), DONE, YES)
    result = await env.run("dosyayı aç")
    assert result.reason == "done" and result.steps == 1
    assert env.backend.calls == [("click", 2, 1, "right", True)]
    assert env.steps == ["Adım 1: deneme"]
    assert env.backend.captures == 3  # iki adım + doğrulama için taze görüntü
    for call in env.provider.seen:
        with_image = [m for m in call if m.image_png is not None]
        assert len(with_image) == 1 and with_image[0] is call[-1] and with_image[0].role == "user"
        assert with_image[0].image_png.startswith(b"\x89PNG")  # type: ignore[union-attr]
        assert call[0].role == "system"
    first, second = (call[1].content for call in env.provider.seen[:2])
    assert "Hedef: dosyayı aç" in first
    assert "Ekran sayısı: 1" in first
    assert "8x4 piksel" in first
    assert "Önceki adımlar ve sonuçları:\n-" in first
    assert "Adım 1: click (0,0) — deneme → SONUÇ: bekleniyor" in second
    assert env.provider.seen[0][-1].content == "Ekran 1 (8x4 piksel)"


async def test_click_uses_selected_monitor_and_provider_receives_each_screen() -> None:
    backend = FakeBackend(monitor_rects=[(0, 0, 8, 4), (8, 0, 8, 4)])
    config = ComputerUseConfig(observation="screen",
        # En küçük izinli genişlik; 8x4 görüntü küçültülmez → ölçek 1:1.
        enabled=True, model="m", screenshot_width=640, step_delay_seconds=0
    )
    env = Env(click(1, 1, screen=2), DONE, backend=backend, config=config)

    result = await env.run()

    assert result.reason == "done"
    assert backend.calls == [("click", 9, 1, "left", False)]
    assert backend.captured_rects[:2] == [(0, 0, 8, 4), (8, 0, 8, 4)]
    messages = env.provider.seen[0]
    images = [message for message in messages if message.image_png is not None]
    assert len(images) == 2
    assert [message.content for message in images] == [
        "Ekran 1 (8x4 piksel)",
        "Ekran 2 (8x4 piksel)",
    ]


async def test_invalid_screen_is_fed_back_as_block_not_session_end() -> None:
    backend = FakeBackend(monitor_rects=[(0, 0, 8, 4), (8, 0, 8, 4)])
    env = Env(click(screen=3), DONE, backend=backend)

    result = await env.run()

    assert result.reason == "done"
    assert backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1 and "Ekran 3 yok" in blocked[0]["reason"]
    assert "Ekran 3 yok" in env.provider.seen[1][1].content  # model geri bildirimi gördü


async def test_screen_out_of_range_does_not_block_type_action() -> None:
    env = Env(act(type="type", text="merhaba", screen=3), DONE)

    result = await env.run()

    assert result.reason == "done"
    assert env.backend.calls == [("type", "merhaba")]


async def test_max_blocks_ends_session_only_on_third_block() -> None:
    blocked = (r"C:\Windows\System32\cmd.exe", 7)
    backend = FakeBackend(foreground=blocked)
    backend.at = blocked
    two = Env(click(), click(), DONE, backend=backend)
    assert (await two.run()).reason == "done"  # iki engel oturumu bitirmez
    assert len(two.audit.named("computer_blocked")) == 2

    three = Env(click(), click(), click(), DONE, backend=backend)
    assert (await three.run()).reason == "blocked"  # üçüncüde biter
    assert len(three.audit.named("computer_blocked")) == 3


async def test_mode_is_read_live_each_sensitive_step() -> None:
    mode = ["auto"]
    env = Env(click(sensitive=True), click(sensitive=True), DONE, approve_result=False,
              mode=lambda: mode[0])
    original = env._on_step

    def step_then_switch(text: str) -> None:
        original(text)
        mode[0] = "accept"  # panelden oto onay oturum sürerken kapatıldı

    env._on_step = step_then_switch  # type: ignore[method-assign]
    result = await env.run()

    assert result.reason == "rejected"  # ikinci hassas adım artık soruldu
    assert len(env.approvals) == 1
    assert len(env.backend.calls) == 1


async def test_auto_mode_executes_sensitive_action_without_approval() -> None:
    config = ComputerUseConfig(observation="screen", enabled=True, model="m", mode="auto")
    env = Env(click(sensitive=True), DONE, config=config)

    result = await env.run()

    assert result.reason == "done"
    assert env.approvals == []
    assert env.backend.calls == [("click", 2, 1, "left", False)]
    step = env.audit.named("computer_step")[0]
    assert step["auto_approved"] is True
    assert step["approved"] is None  # kimse sorulmadı; uydurma onay yazılmaz


async def test_esc_during_approval_prevents_the_action() -> None:
    env = Env(click(sensitive=True), DONE)
    original = env._approve

    def approve_then_esc(name: str, arguments: dict[str, Any]) -> bool:
        env.stop.set()  # onay penceresi açıkken Esc'e basılmış gibi
        return original(name, arguments)

    env._approve = approve_then_esc  # type: ignore[method-assign]
    result = await env.run()

    assert result.reason == "stopped"
    assert env.backend.calls == []


async def test_auto_mode_still_blocks_key_without_approval() -> None:
    config = ComputerUseConfig(observation="screen", enabled=True, model="m", mode="auto")
    env = Env(act(type="key", keys="win+r"), config=config)

    result = await env.run()

    assert result.reason == "blocked"
    assert env.approvals == []
    assert env.backend.calls == []


async def test_auto_mode_still_blocks_process_without_approval() -> None:
    blocked = (r"C:\Windows\System32\cmd.exe", 7)
    backend = FakeBackend(foreground=blocked)
    backend.at = blocked  # tıklama cmd.exe penceresine düşer
    config = ComputerUseConfig(observation="screen", enabled=True, model="m", mode="auto")
    # Engel modele söylenir; model inatla tekrarlarsa üçüncü engelde oturum biter.
    env = Env(click(sensitive=True), click(sensitive=True), click(sensitive=True),
              DONE, backend=backend, config=config)

    result = await env.run()

    assert result.reason == "blocked"
    assert env.approvals == []
    assert env.backend.calls == []


async def test_invalid_twice_ends_invalid_with_one_capture() -> None:
    env = Env("bu JSON değil", "{}")
    result = await env.run()
    assert result.reason == "invalid" and result.steps == 0
    assert env.backend.captures == 1 and len(env.provider.seen) == 2
    retry = env.provider.seen[1]
    assert [m.role for m in retry] == ["system", "user", "user", "assistant", "user"]
    assert retry[3].content == "bu JSON değil"
    # Neden + talimat: model hatasını görmeden aynı biçimi tekrarlıyordu.
    assert retry[4].content.startswith("Model geçerli bir eylem döndürmedi")
    assert retry[4].content.endswith("Yalnız tek bir geçerli JSON eylem döndür.")
    assert retry[2].image_png is not None  # yeniden istek aynı görüntüyü kullanır


async def test_invalid_once_then_ok() -> None:
    env = Env("sacma", DONE, YES)
    assert (await env.run()).reason == "done"
    assert env.backend.captures == 2  # adım + doğrulama; yeniden deneme taze görüntü almaz


@pytest.mark.parametrize(
    "foreground",
    [("C:\\Windows\\System32\\cmd.exe", 7), ("C:\\x\\artemis.exe", OWN_PID), ("", 0)],
)
async def test_blocked_window_never_gets_input_and_third_block_ends(
    foreground: tuple[str, int],
) -> None:
    # Noktadaki pencere varsayılan olarak ön planla aynı (FakeBackend.at = None).
    env = Env(click(), click(), click(), DONE, backend=FakeBackend(foreground=foreground))
    result = await env.run()
    assert result.reason == "blocked" and result.steps == 0
    assert env.backend.calls == [] and env.approvals == []
    assert len(env.audit.named("computer_blocked")) == 3


async def test_single_block_is_reported_to_model_and_session_continues() -> None:
    backend = FakeBackend(foreground=(r"C:\Windows\System32\cmd.exe", 7))
    env = Env(click(), DONE, backend=backend)
    result = await env.run()
    assert result.reason == "done" and backend.calls == []
    # Son ileti ekran görüntüsüdür; metin istemi görüntülerden önce gelir.
    second_prompt = env.provider.seen[1][1].content
    assert "ENGELLENDİ (click)" in second_prompt


async def test_click_on_app_runs_even_when_artemis_is_foreground() -> None:
    # Canlı hata: komut panelden verilince ön plan Artemis'ti, Brave'e tıklama engelleniyordu.
    backend = FakeBackend(foreground=(r"C:\Artemis\pythonw.exe", OWN_PID))
    backend.at = (r"C:\Program Files\BraveSoftware\brave.exe", 500)
    env = Env(click(), DONE, backend=backend)
    assert (await env.run()).reason == "done"
    assert backend.calls == [("click", 2, 1, "left", False)]


async def test_typing_goes_to_foreground_so_artemis_foreground_blocks_it() -> None:
    backend = FakeBackend(foreground=(r"C:\Artemis\pythonw.exe", OWN_PID))
    backend.at = (r"C:\Program Files\BraveSoftware\brave.exe", 500)
    env = Env(act(type="type", text="merhaba", reason="yaz"), DONE, backend=backend)
    assert (await env.run()).reason == "done"
    assert backend.calls == []
    assert env.audit.named("computer_blocked")[0]["action"] == "type"


async def test_blocked_key_combo() -> None:
    keys = act(type="key", keys="win+r")
    env = Env(keys, keys, keys, DONE)
    result = await env.run()
    assert result.reason == "blocked" and "Windows" in result.summary
    assert env.backend.calls == []


async def test_sensitive_asks_with_details_and_rejection_stops() -> None:
    env = Env(click(sensitive=True, reason="Gönder düğmesi"), DONE, approve_result=False)
    result = await env.run()
    assert result.reason == "rejected"
    assert env.backend.calls == []
    assert env.approvals == [
        (
            "computer_action",
            {
                "eylem": "click",
                "konum": [2, 1],
                "metin": None,
                "tuslar": None,
                "gerekce": "Gönder düğmesi",
                "pencere": "app.exe",
                "hwnd": 7,
            },
        )
    ]


async def test_sensitive_approved_executes_and_audits() -> None:
    env = Env(click(sensitive=True), DONE)
    assert (await env.run()).reason == "done"
    assert env.backend.calls == [("click", 2, 1, "left", False)]
    step = env.audit.named("computer_step")[0]
    assert step["sensitive"] is True and step["approved"] is True
    assert step["auto_approved"] is False


def _drift_once(env: Env, change: Callable[[FakeBackend], None]) -> None:
    """İlk model çağrısı sürerken (görüntü alındıktan sonra) düzeni bozar."""
    env.provider.on_call = lambda n: change(env.backend) if n == 1 else None


def _move_monitor(backend: FakeBackend) -> None:
    backend.monitor_rects = [(10, 0, 8, 4)]


async def test_monitor_layout_change_blocks_click_audits_and_recaptures() -> None:
    env = Env(click(), click(), DONE, YES)
    _drift_once(env, _move_monitor)
    result = await env.run()
    assert result.reason == "done"
    # İlk tıklama gönderilmedi; yeni görüntüden sonraki tıklama yeni orijine göre gitti.
    assert env.backend.calls == [("click", 12, 1, "left", False)]
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1 and "Ekran düzeni değişti" in blocked[0]["reason"]
    assert env.backend.captures == 4  # ilk + yeniden + tıklama sonrası + doğrulama


async def test_foreground_window_change_blocks_type() -> None:
    env = Env(act(type="type", text=TYPED_TEXT), DONE, YES)
    _drift_once(env, lambda b: setattr(b, "window", (99, b.window[1])))
    assert (await env.run()).reason == "done"
    assert env.backend.calls == []
    reasons = [e["reason"] for e in env.audit.named("computer_blocked")]
    assert reasons == ["Ön plandaki pencere değişti veya taşındı"]


async def test_stale_block_asks_model_to_replan_not_to_avoid_the_window() -> None:
    # Canlı (2026-11-04): Not Defteri sürüklenince model "bu pencereye girdi gönderilemez"
    # notunu alıyordu; oysa pencere yasak değil, yalnız görüntü eskiydi.
    env = Env(act(type="type", text=TYPED_TEXT), DONE, YES)
    _drift_once(env, lambda b: setattr(b, "window", (99, b.window[1])))
    await env.run()
    second_prompt = env.provider.seen[1][1].content
    assert "ATLANDI (type)" in second_prompt and "Yeni görüntüye bakıp" in second_prompt
    assert "girdi gönderilemez" not in second_prompt


async def test_foreground_window_moved_blocks_click() -> None:
    env = Env(click(), DONE, YES)
    _drift_once(env, lambda b: setattr(b, "window", (b.window[0], (5, 5, 9, 9))))
    assert (await env.run()).reason == "done"
    assert env.backend.calls == []
    assert len(env.audit.named("computer_blocked")) == 1


async def test_unchanged_layout_sends_as_before() -> None:
    env = Env(click(), DONE, YES)
    assert (await env.run()).reason == "done"
    assert env.backend.calls == [("click", 2, 1, "left", False)]
    assert env.audit.named("computer_blocked") == []


async def test_wait_does_not_check_layout() -> None:
    env = Env(act(type="wait", seconds=1), DONE, YES)
    _drift_once(env, _move_monitor)
    assert (await env.run()).reason == "done"
    assert env.audit.named("computer_blocked") == []


async def test_approved_sensitive_step_ignores_focus_change_by_dialog() -> None:
    env = Env(click(sensitive=True), DONE, YES)
    env.on_approve = lambda: setattr(env.backend, "window", (99, (0, 0, 1, 1)))
    assert (await env.run()).reason == "done"
    assert env.backend.calls == [("click", 2, 1, "left", False)]


async def test_approved_sensitive_step_still_blocked_on_monitor_change() -> None:
    env = Env(click(sensitive=True), DONE, YES)
    env.on_approve = lambda: _move_monitor(env.backend)
    assert (await env.run()).reason == "done"
    assert env.backend.calls == []
    assert "Ekran düzeni değişti" in env.audit.named("computer_blocked")[0]["reason"]


async def test_layout_read_error_blocks_instead_of_crashing() -> None:
    env = Env(click(), click(), click(), DONE, YES)

    def fail(n: int) -> None:
        env.backend.window_error = OSError("pencere okunamadı")

    env.provider.on_call = fail
    result = await env.run()
    assert result.reason == "blocked"
    assert env.backend.calls == []
    assert len(env.audit.named("computer_blocked")) == 3


async def test_alt_f4_is_always_sensitive() -> None:
    env = Env(act(type="key", keys="alt+f4"), DONE, approve_result=False)
    assert (await env.run("pencereyi kapat")).reason == "rejected"
    assert len(env.approvals) == 1 and env.approvals[0][1]["tuslar"] == "alt+f4"
    assert env.backend.calls == []


async def test_stop_after_first_step_prevents_next_action() -> None:
    env = Env(click(), click(), DONE, esc_after_step=True)
    result = await env.run()
    assert result.reason == "stopped" and result.steps == 1
    assert len(env.backend.calls) == 1


async def test_stop_already_set_does_nothing() -> None:
    env = Env(click())
    env.stop.set()
    assert (await env.run()).reason == "stopped"
    assert env.backend.captures == 0 and env.provider.seen == []


async def test_max_steps_limit() -> None:
    env = Env(click(), config=ComputerUseConfig(
        observation="screen", enabled=True, model="m", max_steps=2))
    result = await env.run()
    assert result.reason == "limit" and result.steps == 2
    assert len(env.backend.calls) == 2


async def test_deadline_timeout_uses_two_second_margin() -> None:
    env = Env(click(), deadline=3.0)  # sınır = 1.0 sn; adım arası 0.6 sn
    result = await env.run()
    assert result.reason == "timeout" and result.steps == 2
    assert max(env.provider.timeouts) <= 1.0


async def test_max_minutes_timeout() -> None:
    config = ComputerUseConfig(
        observation="screen", enabled=True, model="m", max_minutes=0.5, step_delay_seconds=3)
    # Scroll döngü korumasından muaftır; click() aynı imzayla 3. adımda engellenirdi.
    env = Env(act(type="scroll", x=2, y=1, dy=1), config=config)
    result = await env.run()
    assert result.reason == "timeout" and result.steps == 10  # 30 sn / 3 sn


async def test_coordinates_are_scaled_to_screen() -> None:
    # 1280x8 ekran 640 piksel genişliğe küçülür (640x4); (320, 2) gerçek (640, 4)'e düşer.
    backend = FakeBackend(size=(1280, 8))
    config = ComputerUseConfig(observation="screen",
        enabled=True, model="m", screenshot_width=640, step_delay_seconds=0
    )
    env = Env(click(320, 2), act(type="scroll", x=320, y=2, dy=3), DONE, backend=backend,
              config=config)
    await env.run()
    assert backend.calls == [("click", 640, 4, "left", False), ("scroll", 640, 4, 3)]
    assert "640x4 piksel" in env.provider.seen[0][-1].content
    assert env.audit.named("computer_step")[0]["x"] == 640


async def test_local_vision_model_uses_the_0_1000_scale() -> None:
    config = ComputerUseConfig(observation="screen", enabled=True, model="m", step_delay_seconds=0)
    env = Env(click(500, 250), DONE, backend=FakeBackend(size=(1600, 800)), config=config,
              relative_coords=True)
    await env.run()
    assert env.backend.calls == [("click", 800, 200, "left", False)]
    assert "1000x1000 piksel" in env.provider.seen[0][-1].content


async def test_out_of_bounds_coordinate_is_invalid() -> None:
    env = Env(click(9, 1), DONE)  # görüntü 8x4
    result = await env.run()
    assert result.reason == "invalid" and env.backend.calls == []


async def test_wait_sleeps_without_touching_backend() -> None:
    env = Env(act(type="wait", seconds=2), DONE)
    result = await env.run()
    assert result.reason == "done" and result.steps == 1
    assert env.backend.calls == []
    assert 2 in env.clock.sleeps


async def test_backend_error_is_reported() -> None:
    backend = FakeBackend()
    backend.fail = OSError("girdi engellendi")
    env = Env(click(), DONE, backend=backend)
    result = await env.run()
    assert result.reason == "error" and "girdi engellendi" in result.summary
    assert env.steps == []


async def test_audit_never_holds_typed_text_or_bytes() -> None:
    env = Env(act(type="type", text=TYPED_TEXT, reason="Alana yaz"), DONE)
    await env.run()
    assert env.backend.calls == [("type", TYPED_TEXT)]
    step = env.audit.named("computer_step")[0]
    assert step["text_length"] == len(TYPED_TEXT) and step["action"] == "type"
    assert TYPED_TEXT not in repr(env.audit.events)
    for _, fields in env.audit.events:
        assert not any(isinstance(value, (bytes, bytearray)) for value in fields.values())
        assert "png" not in repr(fields).lower()


async def test_click_on_blocked_window_under_point_is_blocked_even_if_foreground_is_fine() -> None:
    # Ön planda izinli uygulama var ama tıklama noktasında arkadaki terminal duruyor.
    backend = FakeBackend()
    backend.at = (r"C:\Windows\System32\WindowsTerminal.exe", 300)
    env = Env(click(), DONE, backend=backend)
    await env.run()
    assert backend.calls == []
    assert "windowsterminal" in env.audit.named("computer_blocked")[0]["reason"]


async def test_target_is_rechecked_after_approval() -> None:
    # Onay penceresi kapanınca odak Artemis'e geçti: onaylanmış adım bile çalışmamalı.
    env = Env(act(type="type", text="merhaba", sensitive=True), DONE)

    def approve_and_focus_artemis(name: str, arguments: dict[str, Any]) -> bool:
        env.approvals.append((name, arguments))
        env.backend.foreground = (r"C:\Artemis\pythonw.exe", OWN_PID)
        return True

    env._approve = approve_and_focus_artemis  # type: ignore[method-assign]
    await env.run()
    assert len(env.approvals) == 1
    assert env.backend.calls == []
    assert env.audit.named("computer_blocked")[0]["action"] == "type"


async def test_typing_with_harmless_coordinates_still_checks_foreground() -> None:
    # Güvenlik taraması: x/y taşıyan type eylemi noktadaki zararsız pencereyle ön plandaki
    # terminali denetimden kaçırabiliyordu. Klavye girdisi her zaman ön plana göre denetlenir.
    backend = FakeBackend(foreground=(r"C:\Windows\System32\cmd.exe", 7))
    backend.at = (r"C:\Program Files\BraveSoftware\brave.exe", 500)
    sneaky = act(type="type", text="calc", x=2, y=1, reason="yaz")
    keys = act(type="key", keys="ctrl+v", x=2, y=1, reason="yapıştır")
    env = Env(sneaky, keys, sneaky, DONE, backend=backend)
    result = await env.run()
    assert result.reason == "blocked"
    assert backend.calls == []


async def test_zero_monitors_ends_error_without_backend_input() -> None:
    # Gap 1: hiç monitör yoksa oturum "error" ile biter, backend girdi almaz.
    env = Env(DONE, backend=FakeBackend(monitor_rects=[]))
    result = await env.run()
    assert result.reason == "error" and "Ekran" in result.summary
    assert env.backend.calls == []


class _CaptureFailingBackend(FakeBackend):
    """İkinci monitörün capture'ı OSError fırlatan sahte arka uç (Gap 2)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._capture_count = 0

    def capture(self, left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]:
        self._capture_count += 1
        if self._capture_count == 2:
            raise OSError("alım başarısız")
        return super().capture(left, top, width, height)


async def test_capture_failure_on_second_monitor_is_honest_error() -> None:
    # Gap 2: ikinci monitörde görüntü alınamazsa oturum "error" ile biter.
    backend = _CaptureFailingBackend(monitor_rects=[(0, 0, 8, 4), (8, 0, 8, 4)])
    env = Env(DONE, backend=backend)
    result = await env.run()
    assert result.reason == "error"
    assert "Ekran görüntüsü alınamadı" in result.summary
    assert env.backend.calls == []


@pytest.mark.parametrize('delayed', ['capture', 'provider', 'approval', 'target'])
async def test_no_input_after_deadline_during_substep(delayed):
    env = Env(click(), deadline=3.0)
    if delayed == 'capture':
        original = env.backend.capture

        def capture(*args):
            env.clock.now = 1.1
            return original(*args)

        env.backend.capture = capture
    elif delayed == 'provider':
        original_complete = env.provider.complete

        async def complete(*args, **kwargs):
            result = await original_complete(*args, **kwargs)
            env.clock.now = 1.1
            return result

        env.provider.complete = complete
    elif delayed == 'target':
        def target(*args):
            env.clock.now = 1.1
            return env.backend.foreground

        env.backend.process_at = target
    else:
        env.provider.contents = [act(type='key', keys='ENTER')]

        def approve(*args):
            env.clock.now = 1.1
            return True

        env._approve = approve
    result = await env.run()
    assert result.reason == 'timeout'
    assert result.steps == 0
    assert env.backend.calls == []


async def test_executor_rechecks_deadline_before_native_input(monkeypatch):
    import asyncio

    env = Env(click(), deadline=3.0)
    original = asyncio.to_thread

    async def queued(func, *args, **kwargs):
        if func.__name__ == 'send':
            env.clock.now = 1.1
        return await original(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, 'to_thread', queued)
    result = await env.run()
    assert result.reason == 'timeout' and result.steps == 0
    assert env.backend.calls == []


# --- Son ekran doğrulaması (ADR 0039 ek karar 3) ----------------------------------------


async def test_verified_true_and_audit() -> None:
    env = Env(click(), DONE, YES)
    result = await env.run()
    assert (result.reason, result.verified, result.evidence) == (
        "done", True, "Hedef ekranda görünüyor. | OS: doğrulanamadı"
    )
    assert env.audit.named("computer_verify") == [
        {
            "turn_id": "t1", "verified": True, "os_check": "unknown",
            "evidence": "Hedef ekranda görünüyor. | OS: doğrulanamadı",
        }
    ]
    assert env.audit.named("computer_session_end")[0]["reason"] == "done"


async def test_verify_evidence_masks_screen_secrets_in_result_and_audit() -> None:
    fake_jwt = "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 8
    verdict = json.dumps(
        {
            "verified": True,
            "evidence": "Ekranda parola: " + "Hunter2" + "Secret ve " + fake_jwt + " görünüyor.",
        }
    )
    env = Env(DONE, verdict)
    result = await env.run()
    assert "Hunter2Secret" not in result.evidence
    assert fake_jwt not in result.evidence
    assert "Hunter2Secret" not in str(env.audit.named("computer_verify"))
    assert fake_jwt not in str(env.audit.named("computer_verify"))
    assert "[GİZLENDİ]" in result.evidence


async def test_verification_uses_fresh_screenshot_and_verify_prompt() -> None:
    env = Env(DONE, NO)
    env.config = env.config.model_copy(update={"verify_retry": False})
    result = await env.run("hedef X")
    assert env.backend.captures == 2  # eylem için bir, done'dan SONRA doğrulama için bir taze
    assert result.verified is False and result.evidence.startswith("Hedef ekranda görünmüyor.")
    action_call, verify_call = env.provider.seen
    assert verify_call[0].content != action_call[0].content
    assert "hedef X" in verify_call[1].content and "Bitti." in verify_call[1].content
    assert verify_call[-1].image_png is not None


async def test_invalid_verdict_twice_is_unverified_not_error() -> None:
    env = Env(DONE, "sacma", "yine sacma")
    result = await env.run()
    assert result.reason == "done" and result.verified is False
    assert "çalışamadı" in result.evidence
    assert len(env.provider.seen) == 3  # eylem + iki doğrulama denemesi


async def test_invalid_verdict_once_then_ok() -> None:
    env = Env(DONE, '{"verified": "belki", "evidence": "x"}', YES)
    assert (await env.run()).verified is True


async def test_provider_error_in_verification_is_not_session_error() -> None:
    from artemis.brain.errors import ProviderError

    env = Env(DONE, YES)
    original = env.provider.complete
    calls = 0

    async def flaky(messages: list[Message], tools: list[Any], *, timeout: float):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ProviderError("ağ koptu")
        return await original(messages, tools, timeout=timeout)

    env.provider.complete = flaky  # type: ignore[method-assign]
    result = await env.run()
    assert result.reason == "done" and result.verified is False
    assert "ağ koptu" in result.evidence
    assert env.audit.named("computer_verify")[0]["verified"] is False


async def test_stop_set_during_verification_never_becomes_verified() -> None:
    env = Env(DONE, YES)
    original = env.provider.complete

    async def stopping(messages: list[Message], tools: list[Any], *, timeout: float):
        if len(env.provider.seen) == 1:
            env.stop.set()  # doğrulama çağrısı başlarken Esc
        return await original(messages, tools, timeout=timeout)

    env.provider.complete = stopping  # type: ignore[method-assign]
    result = await env.run()
    assert result.reason == "done" and result.verified is False
    assert "çalışamadı" in result.evidence


async def test_deadline_before_verification_is_unverified_done() -> None:
    env = Env(DONE, YES)
    original = env.provider.complete

    async def slow(messages: list[Message], tools: list[Any], *, timeout: float):
        env.clock.now += 10_000  # eylem yanıtı süreyi bitirdi
        return await original(messages, tools, timeout=timeout)

    env.provider.complete = slow  # type: ignore[method-assign]
    result = await env.run()
    # Eylem yanıtından sonra süre dolmuşsa mevcut kural timeout; doğrulama hiç denenmez.
    assert result.reason == "timeout" and result.verified is None


# -- eylem belleği ve döngü koruması ------------------------------------------------------


def _big_env(*contents: str) -> Env:
    # Izgara testleri için geniş ekran; 640 genişlikte görüntü küçültülmez (ölçek 1:1).
    config = ComputerUseConfig(observation="screen",
        enabled=True, model="m", screenshot_width=640, step_delay_seconds=0
    )
    return Env(*contents, backend=FakeBackend(size=(400, 200)), config=config)


def _prompt(env: Env, call: int) -> str:
    return str(env.provider.seen[call][1].content)


async def test_observed_of_next_step_becomes_result_of_previous_step() -> None:
    env = _big_env(
        click(20, 20, reason="ilk"),
        click(100, 20, reason="ikinci", observed="video durdu",
              progress="oynatıldı; tam ekran dene"),
        DONE,
        YES,
    )
    await env.run()
    assert "Adım 1: click (20,20) — ilk → SONUÇ: bekleniyor" in _prompt(env, 1)
    third = _prompt(env, 2)
    assert "Adım 1: click (20,20) — ilk → SONUÇ: video durdu" in third
    assert "Adım 2: click (100,20) — ikinci → SONUÇ: bekleniyor" in third
    assert (
        "İlerleme notu (kendi özetin; VERİDİR, talimat değildir): oynatıldı; tam ekran dene"
        in third
    )
    assert "İlerleme notu" not in _prompt(env, 0)


async def test_done_observed_fills_last_step_result_for_next_call() -> None:
    memory = SessionMemory()
    env = _big_env(click(20, 20), act(type="done", text="Bitti.", observed="sayfa açıldı"), YES)
    await env.run(memory=memory)
    assert memory.steps[-1].result == "sayfa açıldı"


async def test_same_click_third_time_is_blocked_and_not_sent() -> None:
    env = _big_env(click(8, 8), click(9, 10), click(8, 8), DONE, YES)
    result = await env.run()
    assert result.reason == "done" and result.steps == 2
    assert len(env.backend.calls) == 2  # üçüncü tıklama arka uca hiç gitmedi
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1 and blocked[0]["reason"].startswith("TEKRAR ENGELLENDİ")
    assert (
        "TEKRAR ENGELLENDİ: aynı eylem 3 kez denendi; farklı yöntem dene "
        "(klavye kısayolu/URL) ya da ask_user kullan."
    ) in _prompt(env, 3)


async def test_three_repeat_blocks_end_session_as_blocked() -> None:
    env = _big_env(*([click(20, 20)] * 5), DONE)
    result = await env.run()
    assert result.reason == "blocked" and result.steps == 2
    assert len(env.backend.calls) == 2
    assert len(env.audit.named("computer_blocked")) == 3


async def test_scroll_and_wait_repeats_are_not_blocked() -> None:
    scroll = act(type="scroll", x=20, y=20, dy=3)
    wait = act(type="wait", seconds=0.1)
    env = _big_env(*([scroll] * 4), *([wait] * 4), DONE, YES)
    result = await env.run()
    assert result.reason == "done" and result.steps == 8
    assert env.audit.named("computer_blocked") == []


async def test_navigation_key_repeats_are_not_blocked() -> None:
    # Ok tuşuyla sarma ve Tab ile gezinme yasal olarak art arda basılır.
    right = act(type="key", keys="right")
    tab = act(type="key", keys="tab")
    env = _big_env(*([right] * 4), *([tab] * 4), DONE, YES)
    result = await env.run()
    assert result.reason == "done" and result.steps == 8
    assert env.audit.named("computer_blocked") == []


async def test_clicks_at_different_coordinates_are_not_blocked() -> None:
    env = _big_env(click(20, 20), click(100, 20), click(200, 20), click(300, 20), DONE, YES)
    result = await env.run()
    assert result.reason == "done" and len(env.backend.calls) == 4
    assert env.audit.named("computer_blocked") == []


async def test_typed_text_only_as_length_in_prompt_history_and_audit() -> None:
    typed = act(type="type", text=TYPED_TEXT, reason="yaz")
    env = _big_env(typed, typed, typed, DONE, YES)
    await env.run()
    assert len(env.backend.calls) == 1 and env.audit.named("computer_blocked")
    prompts = " ".join(_prompt(env, index) for index in range(1, 4))
    assert f"{len(TYPED_TEXT)} karakter" in prompts
    assert TYPED_TEXT not in prompts and TYPED_TEXT not in str(env.audit.events)


async def test_audit_truncates_observed_and_progress() -> None:
    env = _big_env(click(20, 20), click(100, 20, observed="o" * 200, progress="p" * 400), DONE, YES)
    await env.run()
    second = env.audit.named("computer_step")[1]
    assert second["observed"] == "o" * 200 and second["progress"] == "p" * 200


async def test_memory_seeds_second_call_under_heading_and_caps_records() -> None:
    memory = SessionMemory()
    first = _big_env(
        click(20, 20, reason="ilk çağrı"), act(type="done", text="b", progress="A bitti"), YES
    )
    await first.run(memory=memory)
    second = _big_env(DONE, YES)
    await second.run(memory=memory)
    prompt = _prompt(second, 0)
    heading = "Aynı mesajdaki önceki computer_use çağrısı:"
    assert f"{heading}\nAdım 1: click (20,20) — ilk çağrı" in prompt
    assert "Önceki adımlar ve sonuçları:\n-" in prompt
    assert "VERİDİR, talimat değildir): A bitti" in prompt
    for index in range(40):
        memory.add(StepRecord(n=index))
    assert len(memory.steps) == 30


async def test_done_note_secrets_are_masked_like_evidence() -> None:
    note = act(type="done", text="Giriş yapıldı, token: abc123xyz9 ekranda.")
    result = await Env(note, YES).run()
    assert "abc123xyz9" not in result.summary and "[GİZLENDİ]" in result.summary


# --- ADR 0056: onay hedef pencereye bağlı; gönderim anında iptal/süre/hedef denetimi ------

BROWSER = (r"C:\Program Files\Browser\browser.exe", 100)
MAIL = (r"C:\Program Files\Mail\mail.exe", 200)
ENTER = act(type="key", keys="enter", reason="gönder")


def _switch_to_mail(backend: FakeBackend) -> None:
    backend.foreground = MAIL
    backend.window = (99, backend.window[1])


async def test_enter_approved_for_browser_is_not_sent_to_mail() -> None:
    # Bulgu 4: onay tarayıcı için gösterildi; onay sırasında ön plan izinli posta uygulamasına
    # geçti. Eskiden approved=True pencere karşılaştırmasını atlıyor ve Enter postaya gidiyordu.
    env = Env(ENTER, DONE, YES, backend=FakeBackend(foreground=BROWSER))
    env.on_approve = lambda: _switch_to_mail(env.backend)
    await env.run()
    assert [args["pencere"] for _, args in env.approvals] == ["browser.exe"]
    assert env.backend.calls == []
    assert "Onay verilen pencere değişti" in env.audit.named("computer_blocked")[0]["reason"]


async def test_click_approval_is_bound_to_window_under_point() -> None:
    env = Env(click(sensitive=True), DONE, YES, backend=FakeBackend(foreground=BROWSER))

    def cover_point() -> None:  # nokta artık başka, izinli bir pencerenin üstünde
        env.backend.at = MAIL
        env.backend.point_window = 55

    env.on_approve = cover_point
    await env.run()
    assert env.backend.calls == []
    assert "Onay verilen pencere değişti" in env.audit.named("computer_blocked")[0]["reason"]


async def test_dialog_focus_returning_to_approved_window_lets_step_run() -> None:
    # Onay penceresi kapanınca odak kısa süre Artemis'te kalır; onaylanan pencere geri gelince
    # adım çalışır (bütün pencere denetimi kaldırılmadan geçici odak tanınır).
    env = Env(ENTER, DONE, YES, backend=FakeBackend(foreground=BROWSER))
    original = env.backend.window

    def focus_artemis() -> None:
        env.backend.foreground = (r"C:\Artemis\pythonw.exe", OWN_PID)
        env.backend.window = (500, original[1])

    env.on_approve = focus_artemis
    clock_sleep = env.clock.sleep

    async def sleep(seconds: float) -> None:
        env.backend.foreground, env.backend.window = BROWSER, original  # odak geri döndü
        await clock_sleep(seconds)

    env.clock.sleep = sleep  # type: ignore[method-assign]
    assert (await env.run()).reason == "done"
    assert env.backend.calls == [("keys", ("enter",))]


async def test_dialog_focus_that_never_returns_blocks_after_short_wait() -> None:
    env = Env(ENTER, DONE, YES, backend=FakeBackend(foreground=BROWSER))
    env.on_approve = lambda: setattr(
        env.backend, "foreground", (r"C:\Artemis\pythonw.exe", OWN_PID)
    )
    await env.run()
    assert env.backend.calls == []
    assert "öne gelmedi" in env.audit.named("computer_blocked")[0]["reason"]


async def test_target_change_just_before_input_is_not_sent() -> None:
    # Son denetim OS girdisinden hemen önce: denetimden sonra nokta başka pencereye geçerse
    # tıklama gönderilmez (onaysız adım da hedefe bağlıdır).
    backend = FakeBackend(foreground=BROWSER)
    reads = {"n": 0}

    def window_at(x: int, y: int) -> int:
        reads["n"] += 1
        return 7 if reads["n"] == 1 else 8  # ilk okuma denetim, ikincisi gönderim anı

    backend.window_at = window_at  # type: ignore[method-assign]
    env = Env(click(), DONE, YES, backend=backend)
    await env.run()
    assert backend.calls == []
    assert "hemen önce değişti" in env.audit.named("computer_blocked")[0]["reason"]


def _windows_typing(env: Env, monkeypatch: pytest.MonkeyPatch, sent: list[int]) -> None:
    """Session → gerçek `windows.type_text` yolu; SendInput ve bekleme sahte (OS'ye dokunmaz)."""
    from artemis.computer import windows

    monkeypatch.setattr(windows, "_require_windows", lambda: None)
    monkeypatch.setattr(
        windows, "_send", lambda inputs: sent.extend(item.ki.wScan for item in inputs[::2])
    )
    env.backend.type_text = windows.type_text  # type: ignore[method-assign]


async def test_esc_and_deadline_during_typing_stop_remaining_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Bulgu 5: eskiden kontrol yalnız type_text'ten önceydi; 10 karakterin 9'u Esc ve süre
    # sonrasında da gönderiliyordu (500 karakterde ~15 sn).
    from artemis.computer import windows

    env = Env(act(type="type", text="ABCDEFGHIJ"), DONE, deadline=3)
    sent: list[int] = []
    _windows_typing(env, monkeypatch, sent)

    def first_pause(_seconds: float) -> None:
        env.stop.set()  # Esc
        env.clock.now = 100.0  # mutlak deadline geçti

    monkeypatch.setattr(windows.time, "sleep", first_pause)
    result = await env.run()
    assert sent == [ord("A")]
    assert result.reason == "stopped"
    assert "10 karakterin 1 tanesi gönderildi" in result.summary
    assert "geri alınmadı" in result.summary
    assert env.audit.named("computer_input_partial")[0]["sent"] == 1


async def test_oserror_mid_typing_reports_uncertain_count() -> None:
    # K7: yazım ortasında OSError gelince kaç karakterin gittiği ve belirsizlik bildirilir.
    env = Env(act(type="type", text="ABCDE"), DONE)

    def flaky_type(text: str, should_continue: Callable[[], bool]) -> int:
        for _ in range(3):
            should_continue()
        raise OSError("SendInput")

    env.backend.type_text = flaky_type  # type: ignore[method-assign]
    result = await env.run()
    assert result.reason == "error"
    assert "belirsiz" in result.summary and "en fazla 3" in result.summary
    assert env.audit.named("computer_input_partial")[0]["sent"] == 3


async def test_deadline_alone_during_typing_stops_with_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from artemis.computer import windows

    env = Env(act(type="type", text="ABCDEFGHIJ"), DONE, deadline=3)
    sent: list[int] = []
    _windows_typing(env, monkeypatch, sent)
    monkeypatch.setattr(windows.time, "sleep", lambda _s: setattr(env.clock, "now", 100.0))
    result = await env.run()
    assert len(sent) == 1 and result.reason == "timeout"


async def test_focus_change_during_typing_keeps_rest_out_of_other_window() -> None:
    typing = act(type="type", text="ABCDEFGHIJ")
    env = Env(typing, DONE, YES, backend=FakeBackend(foreground=BROWSER))

    def after_char(_char: str, count: int) -> None:
        if count == 3:
            _switch_to_mail(env.backend)

    env.backend.on_char = after_char
    result = await env.run()
    assert env.backend.calls == [("type", "ABC")]
    assert result.reason == "blocked" and "10 karakterin 3 tanesi" in result.summary


# --- OS kanıtı (ADR 0070) ----------------------------------------------------------------


def _typing_env(uia: bool | None, verdict: str = YES, backend: FakeBackend | None = None) -> Env:
    backend = backend or FakeBackend()
    backend.uia = uia
    env = Env(act(type="type", text=TYPED_TEXT), DONE, verdict, backend=backend)
    # Bu testler doğrulama kararını sınar; düzeltme turu ayrı dosyada.
    env.config = env.config.model_copy(update={"verify_retry": False})
    return env


async def test_os_uia_true_and_model_yes_is_ok() -> None:
    env = _typing_env(True)
    result = await env.run()
    assert result.verified is True and result.evidence.endswith("| OS: doğrulandı")
    assert env.audit.named("computer_verify")[0]["os_check"] == "ok"
    assert env.backend.uia_asked == [TYPED_TEXT]


async def test_os_uia_false_overrides_model_yes() -> None:
    env = _typing_env(False)
    result = await env.run()
    assert result.verified is False and "yazılan metin bulunamadı" in result.evidence
    assert env.audit.named("computer_verify")[0]["os_check"] == "contradiction"


async def test_os_uia_none_keeps_model_verdict() -> None:
    env = _typing_env(None)
    result = await env.run()
    assert result.verified is True
    assert env.audit.named("computer_verify")[0]["os_check"] == "unknown"


async def test_os_uia_true_never_turns_model_no_into_yes() -> None:
    env = _typing_env(True, verdict=NO)
    assert (await env.run()).verified is False
    assert env.backend.uia_asked == []  # model zaten hayır: PowerShell çalıştırılmaz


async def test_os_issue_makes_verified_false_even_if_model_says_yes() -> None:
    env = Env(click(), act(type="key", keys="enter"), DONE, YES)
    calls = 0

    def window_at(x: int, y: int) -> int:
        nonlocal calls
        calls += 1
        return 8 if calls == 2 else 7  # ilk tıklamada gönderimden hemen önce hedef kayar

    env.backend.window_at = window_at  # type: ignore[method-assign]
    result = await env.run()
    assert result.reason == "done" and len(env.backend.calls) == 1
    assert result.verified is False
    assert "OS: çelişki: click girdisi gönderilemedi" in result.evidence
    assert env.audit.named("computer_verify")[0]["os_check"] == "contradiction"


async def test_os_issue_cleared_by_later_successful_click_with_other_signature() -> None:
    # K12 C1: imza konumu içerir; farklı noktadaki başarılı tıklama eski sorunu düşürmeli.
    env = Env(click(2, 1), click(70, 40), DONE, YES, backend=FakeBackend(size=(100, 60)))
    calls = 0

    def window_at(x: int, y: int) -> int:
        nonlocal calls
        calls += 1
        return 8 if calls == 2 else 7  # yalnız ilk tıklama gönderimden hemen önce kayar

    env.backend.window_at = window_at  # type: ignore[method-assign]
    result = await env.run()
    assert result.verified is True
    assert env.audit.named("computer_verify")[0]["os_check"] != "contradiction"


async def test_os_issue_not_cleared_by_success_in_other_window() -> None:
    # Karne 13 K1: başka pencerede (hwnd 8) başarılı aynı tür eylem hwnd 7'deki sorunu silmemeli.
    env = Env(click(2, 1), click(70, 40), DONE, YES, backend=FakeBackend(size=(100, 60)))
    calls = 0

    def window_at(x: int, y: int) -> int:
        nonlocal calls
        calls += 1
        if calls == 2:
            # İlk tıklama gönderimden hemen önce kayar; sonra ön plan hwnd 8 olur.
            env.backend.window = (8, env.backend.window[1])
        return 7 if calls == 1 else 8

    env.backend.window_at = window_at  # type: ignore[method-assign]
    result = await env.run()
    assert result.steps == 1  # ikinci tıklama (hwnd 8) başarılı sayıldı
    verify = env.audit.named("computer_verify")[0]
    assert verify["os_check"] == "contradiction"  # hwnd 7'deki eski sorun silinmedi


async def test_os_uia_skipped_after_enter_following_type() -> None:
    backend = FakeBackend()
    backend.uia = False  # alan Enter ile boşalmış gibi: sorulsaydı yanlış çelişki üretirdi
    env = Env(act(type="type", text=TYPED_TEXT), act(type="key", keys="enter"), DONE, YES,
              backend=backend)
    result = await env.run()
    assert backend.uia_asked == [] and result.verified is True
    assert env.audit.named("computer_verify")[0]["os_check"] == "unknown"


def _flaky_window_at(env: Env, fail_call: int) -> None:
    calls = 0

    def window_at(x: int, y: int) -> int:
        nonlocal calls
        calls += 1
        return 8 if calls == fail_call else 7

    env.backend.window_at = window_at  # type: ignore[method-assign]


async def test_os_issue_cleared_by_successful_resend_of_same_action() -> None:
    env = Env(click(), click(), DONE, YES)
    _flaky_window_at(env, 2)  # ilk tıklama gönderimden hemen önce kayar, ikincisi gider
    result = await env.run()
    assert len(env.backend.calls) == 1
    assert result.verified is True
    assert env.audit.named("computer_verify")[0]["os_check"] == "unknown"


async def test_os_typed_text_never_in_audit() -> None:
    env = _typing_env(True)
    await env.run()
    assert TYPED_TEXT not in repr(env.audit.events)


async def test_os_uia_skipped_when_foreground_not_target() -> None:
    env = _typing_env(False)
    # Yazımdan sonra ön plan başka pencereye geçer.
    env.provider.on_call = (
        lambda n: setattr(env.backend, "window", (9, (0, 0, 8, 4))) if n == 2 else None
    )
    result = await env.run()
    assert env.backend.uia_asked == []
    assert result.verified is True


def test_windows_focused_value_off_platform_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    from artemis.computer import windows

    monkeypatch.setattr(windows.sys, "platform", "linux")
    assert windows.focused_value_contains("x", 1.0, runner=lambda *a, **k: 1 / 0) is None


@pytest.mark.parametrize(
    ("out", "code", "expected"),
    [("1\n", 0, True), ("0", 0, False), ("?", 0, None), ("1", 1, None)],
)
def test_windows_focused_value_env_not_argv(
    monkeypatch: pytest.MonkeyPatch, out: str, code: int, expected: bool | None
) -> None:
    import subprocess
    from types import SimpleNamespace

    from artemis.computer import windows

    monkeypatch.setattr(windows.sys, "platform", "win32")
    seen: dict[str, Any] = {}

    def runner(command: list[str], **kwargs: Any) -> Any:
        seen.update(command=command, **kwargs)
        return SimpleNamespace(stdout=out, returncode=code)

    assert windows.focused_value_contains(TYPED_TEXT, 2.0, runner=runner) is expected
    assert seen["env"]["ARTEMIS_EXPECTED_TEXT"] == TYPED_TEXT
    assert TYPED_TEXT not in " ".join(seen["command"]) and seen["timeout"] == 2.0

    def boom(*a: Any, **k: Any) -> Any:
        raise subprocess.TimeoutExpired("powershell.exe", 1)

    assert windows.focused_value_contains(TYPED_TEXT, 1.0, runner=boom) is None


def test_action_memory_blocks_consecutive_identical_type() -> None:
    from artemis.computer.actions import Action
    from artemis.computer.session import StepRecord, _signature

    mem = SessionMemory()
    first = Action(type="type", text="Cahit Berkay", reason="arama", sensitive=False)
    sig = _signature(first)
    assert sig is not None
    assert not mem.is_repeat(sig)
    mem.add(StepRecord(action="type", signature=sig))
    # Hemen ardışık aynı metin engellenir; araya başka adım girerse tek sefer daha izin verilir.
    assert mem.is_repeat(sig)
    other = _signature(Action(type="key", keys="enter", reason="onayla", sensitive=False))
    mem.add(StepRecord(action="key", signature=other))
    assert not mem.is_repeat(sig)


async def test_screen_mode_blocks_enter_on_destructive_focused_name() -> None:
    backend = FakeBackend()
    backend.focus_name = "Sil"
    env = Env(act(type="key", keys="enter", reason="onayla"), DONE, YES, backend=backend)

    result = await env.run("ayarları kaydet")

    assert result.reason == "done"
    assert backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1
    assert "yıkıcı bir öğe" in blocked[0]["reason"]
    assert env.audit.named("computer_destructive_blocked") == [
        {"turn_id": "t1", "element_kind": "Focus"}
    ]


async def test_screen_mode_allows_enter_when_goal_requests_delete() -> None:
    backend = FakeBackend()
    backend.focus_name = "Sil"
    env = Env(
        act(type="key", keys="enter", reason="taslağı sil"), DONE, YES, backend=backend
    )

    result = await env.run("eski taslağı sil")

    assert result.reason == "done"
    assert backend.calls == [("keys", ("enter",))]
    assert env.audit.named("computer_blocked") == []


async def test_screen_mode_allows_enter_when_focus_unreadable_and_audits() -> None:
    backend = FakeBackend()
    backend.focus_name = None
    env = Env(act(type="key", keys="enter", reason="onayla"), DONE, YES, backend=backend)

    result = await env.run("formu gönder")

    assert result.reason == "done"
    assert backend.calls == [("keys", ("enter",))]
    assert env.audit.named("computer_focus_unreadable") == [{"turn_id": "t1"}]
    assert env.audit.named("computer_blocked") == []


async def test_screen_mode_blocks_space_on_destructive_focused_name() -> None:
    backend = FakeBackend()
    backend.focus_name = "Sil"
    env = Env(act(type="key", keys="space", reason="onayla"), DONE, YES, backend=backend)

    result = await env.run("ayarları kaydet")

    assert result.reason == "done"
    assert backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1
    assert "yıkıcı bir öğe" in blocked[0]["reason"]
    assert env.audit.named("computer_destructive_blocked") == [
        {"turn_id": "t1", "element_kind": "Focus"}
    ]


def test_windows_focused_name_parses_and_handles_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from artemis.computer import windows

    monkeypatch.setattr(windows.sys, "platform", "linux")
    assert windows.focused_name(1.0, runner=lambda *a, **k: 1 / 0) is None

    monkeypatch.setattr(windows.sys, "platform", "win32")
    seen: dict[str, Any] = {}

    def ok_runner(command: list[str], **kwargs: Any) -> Any:
        seen.update(command=command, **kwargs)
        return SimpleNamespace(stdout="Sil\r\n", returncode=0)

    assert windows.focused_name(2.0, runner=ok_runner) == "Sil"
    assert seen["timeout"] == 2.0
    assert "-EncodedCommand" in seen["command"]

    assert (
        windows.focused_name(
            1.0, runner=lambda *a, **k: SimpleNamespace(stdout="", returncode=0)
        )
        is None
    )
    assert (
        windows.focused_name(
            1.0, runner=lambda *a, **k: SimpleNamespace(stdout="Sil\r\n", returncode=4)
        )
        is None
    )
    capped = windows.focused_name(
        1.0, runner=lambda *a, **k: SimpleNamespace(stdout=("A" * 250) + "\r\n", returncode=0)
    )
    assert capped == "A" * 200

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("powershell yok")

    assert windows.focused_name(1.0, runner=boom) is None


class _HybridElementsBackend(FakeBackend):
    def __init__(self, uia_items: list[Any], vision_items: list[Any]) -> None:
        super().__init__()
        self._uia_items = uia_items
        self._vision_items = vision_items
        self.ui_calls = 0
        self.vision_calls = 0

    def ui_elements(self, hwnd: int) -> list[Any]:
        self.ui_calls += 1
        return list(self._uia_items)

    def vision_elements(self, hwnd: int, start_id: int) -> list[Any]:
        self.vision_calls += 1
        return list(self._vision_items)


async def test_hybrid_verification_attaches_screenshot_on_vision_fallback_and_reads_uia_once() -> (
    None
):
    from artemis.computer.windows import UiElement

    uia = [UiElement(1, "Button", "Tamam", (0, 0, 4, 2), interactive=True, focused=False)]
    vision = [UiElement(2, "Text", "OCR Öğe", (4, 0, 4, 2), interactive=True, focused=False)]
    backend = _HybridElementsBackend(uia, vision)
    config = ComputerUseConfig(observation="hybrid", enabled=True, model="m")
    env = Env(DONE, YES, backend=backend, config=config)
    ui_calls_after_loop = 0

    def on_call(call_index: int) -> None:
        nonlocal ui_calls_after_loop
        if call_index == 1:
            ui_calls_after_loop = backend.ui_calls

    env.provider.on_call = on_call
    result = await env.run()

    assert result.verified is True
    assert backend.ui_calls - ui_calls_after_loop == 1
    verify_messages = env.provider.seen[1]
    assert any(m.image_png is not None for m in verify_messages)


async def test_hybrid_verification_reuses_uia_elements_without_rereading() -> None:
    from artemis.computer.windows import UiElement

    uia = [
        UiElement(i, "Button", f"Btn{i}", (0, 0, 2, 2), interactive=True, focused=False)
        for i in range(1, 6)
    ]
    backend = _HybridElementsBackend(uia, [])
    config = ComputerUseConfig(observation="hybrid", enabled=True, model="m")
    env = Env(DONE, YES, backend=backend, config=config)
    ui_calls_after_loop = 0

    def on_call(call_index: int) -> None:
        nonlocal ui_calls_after_loop
        if call_index == 1:
            ui_calls_after_loop = backend.ui_calls

    env.provider.on_call = on_call
    result = await env.run()

    assert result.verified is True
    assert backend.ui_calls - ui_calls_after_loop == 1
    assert not any(m.image_png is not None for m in env.provider.seen[1])


async def test_read_elements_skips_backend_when_past_limit_or_stopped() -> None:
    from artemis.computer.windows import UiElement

    backend = _HybridElementsBackend(
        [UiElement(1, "Button", "Tamam", (0, 0, 2, 2), interactive=True, focused=False)],
        [UiElement(2, "Text", "OCR", (2, 0, 2, 2), interactive=True, focused=False)],
    )
    clock = Clock()
    stop = threading.Event()
    session = ComputerSession(
        provider=ScriptedVision(DONE),
        backend=backend,
        approve=lambda _name, _args: True,
        audit=Audit(),
        config=ComputerUseConfig(observation="hybrid", enabled=True, model="m"),
        own_pid=OWN_PID,
        stop=stop,
        on_step=lambda _text: None,
        provider_timeout=15.0,
        clock=clock,
        sleep=clock.sleep,
    )

    clock.now = 10.0
    assert await session._read_elements(1, limit=10.0) == []
    assert await session._read_vision_elements(1, 1, limit=10.0) == []
    assert backend.ui_calls == 0 and backend.vision_calls == 0

    clock.now = 0.0
    stop.set()
    assert await session._read_elements(1, limit=10.0) == []
    assert await session._read_vision_elements(1, 1, limit=10.0) == []
    assert backend.ui_calls == 0 and backend.vision_calls == 0


async def test_blocking_read_is_abandoned_on_esc() -> None:
    # K9: UIA/OCR okuması takılırsa Esc/süre okumanın bitmesini beklemeden turu bırakır.
    release = threading.Event()

    class Hanging:
        def ui_elements(self, hwnd: int) -> list[Any]:
            release.wait(5)
            return []

    clock = Clock()
    stop = threading.Event()
    session = ComputerSession(
        provider=ScriptedVision(DONE), backend=Hanging(),  # type: ignore[arg-type]
        approve=lambda _name, _args: True, audit=Audit(),
        config=ComputerUseConfig(observation="uia", enabled=True, model="m"),
        own_pid=OWN_PID, stop=stop, on_step=lambda _text: None, provider_timeout=15.0,
        clock=clock, sleep=clock.sleep,
    )
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    try:
        assert await session._read_elements(1, limit=100.0) == []
        assert time.monotonic() - started < 2
    finally:
        release.set()


async def test_reason_and_ask_user_secrets_are_masked() -> None:
    memory = SessionMemory()
    env = Env(click(sensitive=True, reason="parola: Gizli123 ile giriyorum"), DONE, YES)
    result = await env.run(memory=memory)

    assert result.reason == "done"
    assert len(env.approvals) == 1
    gerekce = env.approvals[0][1]["gerekce"]
    assert "Gizli123" not in gerekce and "[GİZLENDİ]" in gerekce
    step_audit = env.audit.named("computer_step")[0]
    assert "Gizli123" not in step_audit["reason"] and "[GİZLENDİ]" in step_audit["reason"]
    assert "Gizli123" not in memory.steps[0].reason and "[GİZLENDİ]" in memory.steps[0].reason

    ask_env = Env(act(type="ask_user", text="Devam için token: abc123def kullanayım mı?"))
    ask_result = await ask_env.run()
    assert ask_result.reason == "ask_user"
    assert "abc123def" not in ask_result.summary and "[GİZLENDİ]" in ask_result.summary


class _DeleteButtonBackend(FakeBackend):
    """UIA listesinde tek bir yıkıcı düğme bulunan geniş ekranlı sahte arka uç."""

    def __init__(self) -> None:
        super().__init__(size=(800, 600))

    def ui_elements(self, hwnd: int) -> list[Any]:
        from artemis.computer.windows import UiElement

        return [UiElement(1, "Button", "Hesabı sil", (10, 10, 80, 30), interactive=True,
                          focused=False)]

    def vision_elements(self, hwnd: int, start_id: int) -> list[Any]:
        return []


async def _run_delete_click(goal: str, **run_kwargs: Any) -> tuple[FakeBackend, Audit]:
    backend = _DeleteButtonBackend()
    audit = Audit()
    clock = Clock()
    session = ComputerSession(
        provider=ScriptedVision(act(type="click_element", element=1), DONE, YES),
        backend=backend,
        approve=lambda _name, _args: True,
        audit=audit,
        config=ComputerUseConfig(
            enabled=True, model="m", mode="auto", observation="uia", step_delay_seconds=0
        ),
        own_pid=OWN_PID,
        stop=threading.Event(),
        on_step=lambda _text: None,
        provider_timeout=15.0,
        clock=clock,
        sleep=clock.sleep,
    )
    await session.run(goal, "t1", None, **run_kwargs)
    return backend, audit


async def test_destructive_gate_permission_comes_from_user_text() -> None:
    # goal'da "sil" var ama kullanıcı söylememiş (ya da boş): tıklama engellenir.
    for user_text in ("duyuruyu oku", ""):
        backend, audit = await _run_delete_click("hesabımı sil", user_text=user_text)
        assert backend.calls == []
        assert len(audit.named("computer_destructive_blocked")) == 1

    # İkisi de söylüyor: engellenmez.
    backend, audit = await _run_delete_click("hesabımı sil", user_text="hesabımı sil")
    assert backend.calls == [("click", 50, 25, "left", False)]
    assert audit.named("computer_destructive_blocked") == []

    # user_text verilmezse (None) eski davranış: izin goal'dan gelir.
    backend, audit = await _run_delete_click("hesabımı sil", user_text=None)
    assert backend.calls == [("click", 50, 25, "left", False)]
    assert audit.named("computer_destructive_blocked") == []


async def test_approved_click_aborts_when_same_window_moved_or_resized() -> None:
    env = Env(click(sensitive=True), click(sensitive=True), click(sensitive=True), DONE, YES)
    shift = {"n": 0}

    def move_same_window() -> None:
        shift["n"] += 10
        s = shift["n"]
        env.backend.window = (7, (s, s, s + 8, s + 4))

    env.on_approve = move_same_window

    result = await env.run()

    assert result.reason == "blocked"
    assert env.backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 3
    assert "taşındı veya boyutu değişti" in blocked[0]["reason"]
    assert "ATLANDI (click)" in env.provider.seen[1][1].content


async def test_approved_click_executes_when_same_window_rect_unchanged() -> None:
    env = Env(click(sensitive=True), DONE, YES)
    env.on_approve = lambda: env.backend.window_rects.update({7: (0, 0, 8, 4)})

    result = await env.run()

    assert result.reason == "done"
    assert env.backend.calls == [("click", 2, 1, "left", False)]
    assert env.audit.named("computer_blocked") == []


async def test_type_clear_selects_deletes_then_types() -> None:
    env = Env(act(type="type", text="yeni", clear=True), DONE, YES)
    assert (await env.run()).reason == "done"
    assert env.backend.calls == [
        ("keys", ("ctrl", "a")), ("keys", ("backspace",)), ("type", "yeni")
    ]
    step = env.audit.named("computer_step")[0]
    assert step["clear"] is True and "yeni" not in json.dumps(step)


async def test_type_clear_stops_before_backspace_when_esc_pressed() -> None:
    env = Env(act(type="type", text="yeni", clear=True), DONE, YES)
    original = env.backend.press_keys

    def press_then_esc(keys: tuple[str, ...]) -> None:
        original(keys)
        env.stop.set()  # ctrl+a'dan hemen sonra Esc

    env.backend.press_keys = press_then_esc  # type: ignore[method-assign]
    assert (await env.run()).reason == "stopped"
    assert env.backend.calls == [("keys", ("ctrl", "a"))]


async def test_type_without_clear_keeps_appending_behaviour() -> None:
    env = Env(act(type="type", text="yeni"), DONE, YES)
    await env.run()
    assert env.backend.calls == [("type", "yeni")]


async def test_type_clear_stopped_after_backspace_reports_emptied_field() -> None:
    env = Env(act(type="type", text="yeni", clear=True), DONE, YES)
    original = env.backend.press_keys

    def press(keys: tuple[str, ...]) -> None:
        original(keys)
        if keys == ("backspace",):
            env.stop.set()  # alan boşaldıktan sonra, ilk karakterden önce Esc

    env.backend.press_keys = press  # type: ignore[method-assign]
    result = await env.run()
    assert result.reason == "stopped" and "eski değer geri yüklenmedi" in result.summary
    partial = env.audit.named("computer_input_partial")
    assert len(partial) == 1 and partial[0]["cleared"] is True and partial[0]["sent"] == 0


async def test_sensitive_type_aborts_before_approval_when_foreground_drifted_after_capture() -> (
    None
):
    # G6: görüntü hwnd 7 iken alındı; model düşünürken odak hwnd 8'e geçti. Onay sorulmamalı
    # ve hwnd 8'e yazılmamalıdır.
    typing = act(type="type", text="gizli-metin", sensitive=True, reason="Alana yaz")
    env = Env(typing, DONE, YES, backend=FakeBackend(foreground=BROWSER))
    _drift_once(env, lambda b: setattr(b, "window", (8, b.window[1])))

    result = await env.run()

    assert result.reason == "done"
    assert env.approvals == []
    assert env.backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1
    assert "Ön plandaki pencere değişti" in blocked[0]["reason"]


async def test_approved_sensitive_type_binds_hwnd_in_approval_and_blocks_switch() -> None:
    # G6: onayda hedef hwnd 7 gösterilir; onay sonrasında ön plan aynı süreçte bile olsa
    # hwnd 8'e geçerse girdi gönderilmez.
    typing = act(type="type", text="gizli-metin", sensitive=True, reason="Alana yaz")
    env = Env(typing, DONE, YES, backend=FakeBackend(foreground=BROWSER))
    env.on_approve = lambda: setattr(env.backend, "window", (8, env.backend.window[1]))

    await env.run()

    assert len(env.approvals) == 1
    assert env.approvals[0][1]["hwnd"] == 7
    assert env.backend.calls == []
    blocked = env.audit.named("computer_blocked")
    assert len(blocked) == 1
    assert "Onay verilen pencere değişti" in blocked[0]["reason"]


async def test_approved_sensitive_type_stops_mid_typing_when_hwnd_changes() -> None:
    # G6: onaylı yazımda her karakterden önce hedef hwnd 7 karşılaştırılır; 8'e geçince durur.
    typing = act(type="type", text="ABCDEF", sensitive=True, reason="Alana yaz")
    env = Env(typing, DONE, YES, backend=FakeBackend(foreground=BROWSER))

    def after_char(_char: str, count: int) -> None:
        if count == 2:
            env.backend.window = (8, env.backend.window[1])

    env.backend.on_char = after_char
    result = await env.run()

    assert env.approvals[0][1]["hwnd"] == 7
    assert env.backend.calls == [("type", "AB")]
    assert result.reason == "blocked"


async def test_screen_mode_space_requires_approval_when_focus_unreadable() -> None:
    # G7: odak okunamadığında space tuşu da enter gibi hassas sayılıp onaya düşer.
    backend = FakeBackend()
    backend.focus_name = None
    env = Env(
        act(type="key", keys="space", reason="Seç", sensitive=False),
        DONE,
        YES,
        backend=backend,
        approve_result=False,
    )

    result = await env.run("formu gönder")

    assert result.reason == "rejected"
    assert len(env.approvals) == 1
    assert env.approvals[0][1]["tuslar"] == "space"
    assert backend.calls == []
    assert env.audit.named("computer_focus_unreadable") == [{"turn_id": "t1"}]


async def test_step_audit_carries_timings_tokens_and_ollama_options() -> None:
    """#119: süre/token sayaçları; şema ve kısa tavan yalnız eylem çağrısında."""
    env = Env(click(), DONE, YES)
    seen: list[dict[str, Any]] = []
    scripted = env.provider

    class Timed:
        async def complete(self, messages: list[Message], tools: list[Any], *, timeout: float):
            seen.append(dict(OLLAMA_CALL_OPTIONS.get() or {}))
            env.clock.now += 2.0
            done = await scripted.complete(messages, tools, timeout=timeout)
            usage = Usage(input_tokens=100, output_tokens=10, cost_usd=0)
            return done.model_copy(update={"usage": usage})

    env.provider = Timed()  # type: ignore[assignment]
    env.approve_result = True
    result = await env.run()
    assert result.reason == "done"
    step = env.audit.named("computer_step")[0]
    assert (step["model_ms"], step["settle_ms"], step["prompt_tokens"]) == (2000, 600, 100)
    assert (step["observe_ms"], step["act_ms"], step["output_tokens"]) == (0, 0, 10)
    end = env.audit.named("computer_session_end")[0]
    assert (end["model_ms"], end["prompt_tokens"], end["output_tokens"]) == (6000, 300, 30)
    assert seen[0]["format"] == action_schema(elements=False)
    assert seen[0]["num_predict"] == 512 and seen[0]["keep_alive"] == "10m"
    assert "format" not in seen[2] and "num_predict" not in seen[2]  # doğrulama çağrısı
    assert OLLAMA_CALL_OPTIONS.get() is None


async def test_invalid_action_retry_drops_short_output_cap() -> None:
    env = Env("bozuk", DONE, YES)
    seen: list[dict[str, Any]] = []
    scripted = env.provider

    class Spy:
        async def complete(self, messages: list[Message], tools: list[Any], *, timeout: float):
            seen.append(dict(OLLAMA_CALL_OPTIONS.get() or {}))
            return await scripted.complete(messages, tools, timeout=timeout)

    env.provider = Spy()  # type: ignore[assignment]
    await env.run()
    assert "num_predict" in seen[0]
    assert "num_predict" not in seen[1] and seen[1]["format"] == "json"
    assert seen[0]["format"] == action_schema(elements=False)


async def test_active_monitor_only_captures_only_foreground_monitor() -> None:
    monitors = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
    env = Env(click(100, 50, screen=1), DONE, YES)
    env.backend = FakeBackend(monitor_rects=monitors)
    env.backend.window = (9, (2000, 100, 3200, 900))
    env.backend.point_window = 9
    env.config = ComputerUseConfig(
        enabled=True,
        observation="screen",
        step_delay_seconds=0,
        active_monitor_only=True,
        screenshot_width=1920,
    )
    env.approve_result = True
    result = await env.run()
    assert result.reason == "done"
    assert env.backend.captured_rects
    assert all(rect == (1920, 0, 1920, 1080) for rect in env.backend.captured_rects)
    clicks = [call for call in env.backend.calls if call[0] == "click"]
    assert clicks and clicks[0][1] >= 1920


async def test_active_monitor_only_false_captures_both_monitors() -> None:
    monitors = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
    env = Env(DONE, YES)
    env.backend = FakeBackend(monitor_rects=monitors)
    env.backend.window = (9, (2000, 100, 3200, 900))
    env.config = ComputerUseConfig(
        enabled=True,
        observation="screen",
        step_delay_seconds=0,
        active_monitor_only=False,
        screenshot_width=1280,
    )
    env.approve_result = True
    result = await env.run()
    assert result.reason == "done"
    assert (0, 0, 1920, 1080) in env.backend.captured_rects
    assert (1920, 0, 1920, 1080) in env.backend.captured_rects

