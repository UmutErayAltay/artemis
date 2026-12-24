"""computer_use aracı (ADR 0039): risk, ayar kapıları, gizlilik, sonuç dürüstlüğü, masaüstü host'u.

Gerçek fare/klavye/ekran yok; host, sağlayıcı ve arka uç sahtedir. Esc kısayolu da sahtedir.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import ValidationError

import artemis.channels.desktop.computer_host as host_module
from artemis.brain.models import ToolCall
from artemis.channels.desktop.computer_host import ComputerHost, SessionHandles
from artemis.config.settings import (
    ComputerUseConfig,
    EndpointConfig,
    ModelConfig,
    PerceptionConfig,
    Settings,
)
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate, TurnState
from artemis.tools.base import Risk, ToolContext
from artemis.tools.registry import discover_tools
from tests.test_computer_session import DONE, NO, YES, FakeBackend, ScriptedVision, click

CALL = ToolCall(id="c", name="computer_use", arguments={"goal": "Not Defteri'ni aç"})


class FakeHost:
    def __init__(self) -> None:
        self.stop = threading.Event()
        self.steps: list[str] = []
        self.approvals: list[str] = []
        self.sessions = 0

    @contextmanager
    def session(self) -> Iterator[SessionHandles]:
        self.sessions += 1
        yield self.stop, self.steps.append, self._approve

    def _approve(self, name: str, arguments: dict[str, Any]) -> bool:
        self.approvals.append(name)
        return True


def model(provider: str = "ollama") -> ModelConfig:
    return ModelConfig(provider=provider, model="vision-1", input_per_million=0,  # type: ignore[arg-type]
                       output_per_million=0)


def env(
    tmp_path: Path,
    *,
    enabled: bool = True,
    provider: str = "ollama",
    allow_cloud: bool = False,
    host: bool = True,
    replies: tuple[str, ...] = (click(), DONE, YES),
    mode: Literal["accept", "auto"] = "accept",
) -> tuple[SafetyGate, ToolContext, FakeHost, FakeBackend, ScriptedVision]:
    settings = Settings(
        workspace=tmp_path,
        models={"vision": model(provider)},
        computer_use=ComputerUseConfig(observation="screen",
            enabled=enabled, model="vision" if enabled else "", step_delay_seconds=0, mode=mode
        ),
        perception=PerceptionConfig(allow_cloud_screen=allow_cloud),
    )
    context = ToolContext(tmp_path, settings, AuditLog(tmp_path / "audit.jsonl"), turn_id="t1")
    fake_host, backend, vision = FakeHost(), FakeBackend(), ScriptedVision(*replies)
    if host:
        context.services["computer_host"] = fake_host
    context.services["computer_backend"] = backend
    context.services["computer_provider"] = vision
    return SafetyGate(discover_tools()), context, fake_host, backend, vision


def never(name: str, arguments: dict[str, Any]) -> bool:
    pytest.fail("Onay sorulmamalıydı.")


def test_registry_discovers_tool_with_expected_traits() -> None:
    tool = discover_tools().get("computer_use")
    assert tool is not None
    assert tool.external is True and tool.outbound is True and tool.content_kind == "screen"
    assert tool.risk is Risk.CONFIRM_REQUIRED


def test_risk_follows_enabled_flag(tmp_path: Path) -> None:
    gate, context, *_ = env(tmp_path, enabled=False)
    tool = discover_tools().get("computer_use")
    assert tool is not None
    args = tool.args_model(goal="x")
    assert tool.risk_for(args, context) is Risk.READ_ONLY
    gate, context, *_ = env(tmp_path, enabled=True)
    assert tool.risk_for(args, context) is Risk.CONFIRM_REQUIRED
    gate, context, *_ = env(tmp_path, enabled=True, mode="auto")
    assert tool.risk_for(args, context) is Risk.SIDE_EFFECT


async def test_auto_mode_skips_the_start_and_its_taint(tmp_path: Path) -> None:
    # Kullanıcının bilerek açtığı kipte bilgisayar kullanımı başlangıcı sorulmaz. Ekran
    # adımları her tur dış içerik ürettiği için tur içi/önceki tur lekesi de bu aracı
    # durdurmaz (ADR 0039 ek karar); başka araçların kuralı değişmez.
    for state in (TurnState(), TurnState(tainted=True), TurnState(history_external=True)):
        gate, context, *_ = env(tmp_path, mode="auto")
        result = await gate.dispatch(CALL, context, state, never)
        assert result.status == "ok"


async def test_auto_mode_does_not_relax_other_tools(tmp_path: Path) -> None:
    # Aynı kipte kapsam dışı araçlar (kapatma, dosya/rutin silme) yine onay sorar;
    # ses, uygulama kapatma (VS Code) ve temiz rutin kaydı oto onayda sorulmaz.
    asked: list[str] = []

    def refuse(name: str, arguments: dict[str, Any]) -> bool:
        asked.append(name)
        return False

    for name, arguments in (
        ("power", {"action": "shutdown"}),
        ("delete_file", {"path": "x.txt"}),
        ("window_list", {}),
    ):
        gate, context, *_ = env(tmp_path, mode="auto")
        asked.clear()
        await gate.dispatch(
            ToolCall(id="t", name=name, arguments=arguments),
            context,
            TurnState(tainted=True),
            refuse,
        )
        if arguments:  # window_list READ_ONLY: onay sorulmaz, kapsam dışı yan etkililer sorar
            assert asked == [name]


async def test_auto_mode_skips_volume_close_app_and_clean_routine_save(tmp_path: Path) -> None:
    import types

    from artemis.tools.system_control import SystemOutcome

    settings = Settings(
        workspace=tmp_path,
        applications={"Visual Studio Code": "code.exe"},
        computer_use=ComputerUseConfig(mode="auto"),
        routines={"enabled": True},  # type: ignore[arg-type]
        persist_memory=False,
    )
    context = ToolContext(tmp_path, settings, AuditLog(tmp_path / "audit.jsonl"), turn_id="t1")
    context.services["desktop"] = types.SimpleNamespace(close_application=lambda _exe: True)
    context.services["system_control"] = types.SimpleNamespace(
        set_volume=lambda level, muted: SystemOutcome(
            "ok", "Ses ayarlandı.", level=level or 35, muted=bool(muted)
        )
    )
    gate = SafetyGate(discover_tools())

    vol_step = [{"tool": "volume_set", "arguments": {"level": 30}}]
    for name, arguments, state in (
        ("volume_set", {"level": 35}, TurnState(tainted=True)),
        ("close_application", {"name": "Visual Studio Code"}, TurnState(tainted=True)),
        ("routine_save", {"name": "sabah", "steps": vol_step}, TurnState()),
    ):
        call_item = ToolCall(id="x", name=name, arguments=arguments)
        res = await gate.dispatch(call_item, context, state, never)
        assert res.success, (name, res.message)
    # ADR 0090 (#37): dış içerik bağlamdayken rutin kaydı auto kipte de onay sorar.
    asked: list[str] = []

    def deny(tool: str, _arguments: object) -> bool:
        asked.append(tool)
        return False

    for name, state in (
        ("aksam", TurnState(tainted=True)),
        ("gece", TurnState(history_external=True)),
    ):
        call_item = ToolCall(
            id="x", name="routine_save", arguments={"name": name, "steps": vol_step}
        )
        res = await gate.dispatch(call_item, context, state, deny)
        assert res.status == "denied", (name, res.message)
    assert asked == ["routine_save", "routine_save"]

    events = [
        line for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sum('"event": "approval_skipped"' in line for line in events) == 3


@pytest.mark.parametrize("goal", ["", "x" * 501])
def test_goal_length_is_validated(goal: str) -> None:
    tool = discover_tools().get("computer_use")
    assert tool is not None
    with pytest.raises(ValidationError):
        tool.args_model(goal=goal)


async def test_disabled_says_off_and_asks_nothing(tmp_path: Path) -> None:
    gate, context, host, backend, vision = env(tmp_path, enabled=False)
    result = await gate.dispatch(CALL, context, TurnState(), never)
    assert result.success is False and "kapalı" in result.message
    assert host.sessions == 0 and backend.captures == 0 and vision.seen == []


async def test_missing_host_is_honest(tmp_path: Path) -> None:
    gate, context, _, backend, _ = env(tmp_path, host=False)
    result = await gate.dispatch(CALL, context, TurnState(), lambda *_: True)
    assert result.success is False and "masaüstü" in result.message
    assert backend.captures == 0


async def test_cloud_screen_refused_before_capture(tmp_path: Path) -> None:
    gate, context, host, backend, vision = env(tmp_path, provider="openrouter")
    result = await gate.dispatch(CALL, context, TurnState(), lambda *_: True)
    assert result.success is False and "allow_cloud_screen" in result.message
    assert host.sessions == 0 and backend.captures == 0 and vision.seen == []


async def test_cloud_allowed_with_permission(tmp_path: Path) -> None:
    gate, context, *_ = env(tmp_path, provider="openrouter", allow_cloud=True)
    result = await gate.dispatch(CALL, context, TurnState(), lambda *_: True)
    assert result.status == "ok"


async def test_happy_path_is_verified_on_screen(tmp_path: Path) -> None:
    gate, context, host, backend, _ = env(tmp_path)
    asked: list[dict[str, Any]] = []

    def approve(name: str, arguments: dict[str, Any]) -> bool:
        asked.append(arguments)
        return True

    state = TurnState()
    result = await gate.dispatch(CALL, context, state, approve)
    assert asked == [{"goal": "Not Defteri'ni aç"}]
    assert result.status == "ok" and result.success is True
    assert result.external is True and result.content_kind == "screen"
    assert result.data == {"reason": "done", "steps": 1, "verified": True}
    assert "Bitti." in result.message and "Ekranda doğrulandı" in result.message
    # Yerel model 0-1000 ölçeğinde nokta verir: (2, 1) küçük ekranda köşeye düşer.
    assert backend.calls == [("click", 0, 0, "left", False)]
    assert host.sessions == 1 and host.steps == ["Adım 1: deneme"]
    assert state.tainted is True


async def test_unverified_done_stays_sent(tmp_path: Path) -> None:
    for replies in ((click(), DONE, NO, DONE, NO), (click(), DONE, "sacma", "sacma")):
        gate, context, *_ = env(tmp_path, replies=replies)
        result = await gate.dispatch(CALL, context, TurnState(), lambda *_: True)
        assert result.status == "sent" and result.success is False
        assert result.data == {"reason": "done", "steps": 1, "verified": False}
        assert "ekranda doğrulanamadı" in result.message
        assert result.external is True and result.content_kind == "screen"


async def test_cancelled_context_stops_before_next_action(tmp_path: Path) -> None:
    gate, context, host, backend, _ = env(tmp_path)
    context.cancelled.set()
    tool = gate.registry.get("computer_use")  # kapı iptal edilmiş bağlamı kendisi keser
    assert tool is not None
    result = await tool.execute(tool.args_model(goal="x"), context)
    assert result.data["reason"] == "stopped"
    assert backend.calls == []


# --- ComputerHost (Esc kısayolu sahte) -----------------------------------------------


class FakeHotkey:
    registered = True
    instances: list[FakeHotkey] = []

    def __init__(self, text: str, on_press: Callable[[], None]) -> None:
        self.text, self.on_press, self.stopped = text, on_press, False
        FakeHotkey.instances.append(self)

    def start(self) -> bool:
        return FakeHotkey.registered

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def fake_hotkey(monkeypatch: pytest.MonkeyPatch) -> type[FakeHotkey]:
    FakeHotkey.instances = []
    FakeHotkey.registered = True
    monkeypatch.setattr(host_module, "GlobalHotkey", FakeHotkey)
    return FakeHotkey


def test_host_esc_sets_stop_and_status_is_cleared(fake_hotkey: type[FakeHotkey]) -> None:
    statuses: list[str] = []
    host = ComputerHost(lambda *_: True, statuses.append)
    with host.session() as (stop, on_step, approve):
        hotkey = fake_hotkey.instances[0]
        assert hotkey.text == "escape" and not stop.is_set()
        hotkey.on_press()
        hotkey.on_press()
        assert stop.is_set()
        on_step("Adım 1: x")
        assert approve("computer_action", {}) is True
    assert hotkey.stopped
    assert statuses == ["Durdurmak için Esc'e bir kez daha basın", "Adım 1: x", ""]


def test_host_esc_also_cancels_turn(fake_hotkey: type[FakeHotkey]) -> None:
    calls: list[bool] = []
    host = ComputerHost(lambda *_: True, lambda _: None, on_escape=lambda: calls.append(True))
    with host.session() as (stop, _, _):
        fake_hotkey.instances[0].on_press()
        fake_hotkey.instances[0].on_press()
        # Bayrak önce kalkar: tur iptali yetişmese de sıradaki eylem çalışmaz.
        assert stop.is_set() and calls == [True]


def test_host_single_esc_does_not_stop_but_warns(fake_hotkey: type[FakeHotkey]) -> None:
    """Modelin kendi tek Esc'i oturumu bitirmez; ilk basış yalnız uyarır."""
    statuses: list[str] = []
    calls: list[bool] = []
    host = ComputerHost(lambda *_: True, statuses.append, on_escape=lambda: calls.append(True))
    with host.session() as (stop, _, _):
        fake_hotkey.instances[0].on_press()
        assert not stop.is_set() and calls == []
    assert statuses[0] == "Durdurmak için Esc'e bir kez daha basın"


def test_host_double_esc_respects_time_window(fake_hotkey: type[FakeHotkey]) -> None:
    now = [100.0]
    host = ComputerHost(lambda *_: True, lambda _: None, clock=lambda: now[0])
    with host.session() as (stop, _, _):
        press = fake_hotkey.instances[0].on_press
        press()
        now[0] += host_module.ESC_DOUBLE_WINDOW + 0.1  # pencere geçti: bu yeni ilk basış
        press()
        assert not stop.is_set()
        now[0] += 0.5  # pencere içinde ikinci basış
        press()
        assert stop.is_set()


def test_host_stop_active_still_stops_in_one_call(fake_hotkey: type[FakeHotkey]) -> None:
    """Telegram /durdur gibi doğrudan çağrılar çift basış istemez."""
    host = ComputerHost(lambda *_: True, lambda _: None)
    with host.session() as (stop, _, _):
        assert host.stop_active() is True and stop.is_set()


def test_host_reports_missing_esc_and_still_runs(fake_hotkey: type[FakeHotkey]) -> None:
    fake_hotkey.registered = False
    statuses: list[str] = []
    with ComputerHost(lambda *_: True, statuses.append).session():
        pass
    assert "Esc" in statuses[0] and statuses[-1] == ""


def test_host_allows_one_session_at_a_time(fake_hotkey: type[FakeHotkey]) -> None:
    host = ComputerHost(lambda *_: True, lambda _: None)
    with host.session(), pytest.raises(RuntimeError), host.session():
        pass
    with host.session():  # bitince yeni oturum açılabilir
        pass


async def test_host_session_works_inside_event_loop(fake_hotkey: type[FakeHotkey]) -> None:
    host = ComputerHost(lambda *_: True, lambda _: None)
    with host.session() as (stop, _, _):
        await asyncio.sleep(0)
        assert not stop.is_set()


def test_host_session_lifecycle_callbacks_run_and_cleanup(fake_hotkey: type[FakeHotkey]) -> None:
    events: list[str] = []

    def fail_end() -> None:
        events.append("end")
        raise RuntimeError("boom")

    host = ComputerHost(
        lambda *_: True,
        lambda _: None,
        on_session_start=lambda: events.append("start"),
        on_session_end=fail_end,
    )
    with host.session():
        assert events == ["start"]
    assert events == ["start", "end"]
    assert not host.active


def test_settings_enabled_requires_known_model() -> None:
    with pytest.raises(ValidationError):
        Settings(computer_use=ComputerUseConfig(observation="screen", enabled=True))
    with pytest.raises(ValidationError):
        Settings(models={"a": model()}, computer_use=ComputerUseConfig(
            observation="screen", enabled=True, model="b"))
    Settings(models={"a": model()}, computer_use=ComputerUseConfig(
        observation="screen", enabled=True, model="a"))
    Settings()  # kapalıyken model gerekmez


@pytest.mark.parametrize(
    "field,value",
    [("max_steps", 0), ("max_steps", 101), ("max_minutes", 0.1), ("screenshot_width", 100),
     ("step_delay_seconds", 4), ("bogus", 1)],
)
def test_config_bounds(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        ComputerUseConfig(**{field: value})


async def test_model_chain_falls_through_only_on_retryable_errors() -> None:
    # 429/hız sınırı geçicidir: ilk görsel model takılınca ikincisi aynı görüntüyle çalışır.
    from artemis.brain.errors import ProviderError, RetryableProviderError
    from artemis.brain.models import Completion
    from artemis.tools.plugins.computer import _ModelChain

    class Fixed:
        def __init__(self, name: str, error: ProviderError | None = None) -> None:
            self.name, self.error = name, error

        async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Completion:
            if self.error is not None:
                raise self.error
            return Completion(content=self.name)

    chain = _ModelChain([Fixed("a", RetryableProviderError("429")), Fixed("b")])  # type: ignore[list-item]
    assert (await chain.complete([], [], timeout=1)).content == "b"

    # Kalıcı hata zinciri durdurur: yedek model onu gizlemez.
    chain = _ModelChain([Fixed("a", ProviderError("401")), Fixed("b")])
    with pytest.raises(ProviderError, match="401"):
        await chain.complete([], [], timeout=1)


async def test_runtime_mode_switch_reaches_the_tool_context(tmp_path: Path) -> None:
    # Üst çubuktaki düğme tur başlamadan runtime ayarını değiştirir: sonraki araç çağrısı
    # otomatik kipte çalışmalı, Uygula beklememeli.
    settings = Settings(
        workspace=tmp_path,
        models={"vision": model("ollama")},
        computer_use=ComputerUseConfig(observation="screen",
            enabled=True, model="vision", step_delay_seconds=0, mode="accept"
        ),
    )
    context = ToolContext(tmp_path, settings, AuditLog(tmp_path / "audit.jsonl"), turn_id="t")
    tool = discover_tools().get("computer_use")
    assert tool is not None
    args = tool.args_model(goal="x")
    assert tool.risk_for(args, context) is Risk.CONFIRM_REQUIRED

    computer_use = settings.computer_use.model_copy(update={"mode": "auto"})
    context.settings = settings.model_copy(update={"computer_use": computer_use})

    assert tool.risk_for(args, context) is Risk.SIDE_EFFECT
    assert context.settings.computer_use.mode == "auto"


async def test_model_chain_skips_a_rate_limited_model_for_a_while() -> None:
    # Ölçüldü: haiku dakikalarca 429 verirken her adımda denemek boşa istek harcıyordu.
    from artemis.brain.errors import ProviderError, RateLimitedError
    from artemis.brain.models import Completion
    from artemis.tools.plugins.computer import _ModelChain

    class Fixed:
        def __init__(self, name: str, error: ProviderError | None = None) -> None:
            self.name, self.error, self.calls = name, error, 0

        async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Completion:
            self.calls += 1
            if self.error is not None:
                raise self.error
            return Completion(content=self.name)

    slow = Fixed("a", RateLimitedError("429"))
    fast = Fixed("b")
    chain = _ModelChain([slow, fast])  # type: ignore[list-item]
    for _ in range(3):
        assert (await chain.complete([], [], timeout=1)).content == "b"
    assert slow.calls == 1 and fast.calls == 3


async def test_auto_mode_skips_window_move_on_tainted_turn(tmp_path: Path) -> None:
    # "2. ekrana taşı" / tam ekran adımları da otomatik kipte sorulmaz.
    gate, context, *_ = env(tmp_path, mode="auto")
    call = ToolCall(
        id="m",
        name="window_control",
        arguments={"window_id": 5, "action": "move_to_screen", "screen": 2},
    )
    result = await gate.dispatch(call, context, TurnState(tainted=True), never)
    assert result.status != "denied"
    import json

    events = [
        json.loads(line)["event"]
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert "approval_skipped" in events and "approval" not in events


def test_empty_computer_model_uses_the_main_brain(tmp_path: Path) -> None:
    # Boş `computer_use.model` = ana beyin: görüntü o an seçili ana modele gider.
    from artemis.tools.plugins.computer import vision_models

    base = Settings(
        workspace=tmp_path,
        models={"main": model("ollama"), "other": model("ollama")},
        primary_model="main",
    )
    follow = base.model_copy(
        update={"computer_use": ComputerUseConfig(observation="screen", enabled=True, model="")}
    )
    assert vision_models(follow) == ("main",)

    pinned = base.model_copy(
        update={
            "computer_use": ComputerUseConfig(observation="screen",
                enabled=True, model="other", fallback_models=("main", "other")
            )
        }
    )
    # Sabit model seçilirse o önce gelir; yedekler yinelenmeden eklenir.
    assert vision_models(pinned) == ("other", "main")


class _Fixed:
    """Zincir testleri için: her çağrıda verilen hatayı atar ya da adını döndürür."""

    def __init__(self, name: str, error: Exception | None = None) -> None:
        self.name, self.error, self.calls = name, error, 0

    async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Any:
        from artemis.brain.models import Completion

        self.calls += 1
        if self.error is not None:
            raise self.error
        return Completion(content=self.name)


async def test_model_chain_does_not_cool_down_on_non_429_retryable_errors() -> None:
    from artemis.brain.errors import RetryableProviderError
    from artemis.tools.plugins.computer import _ModelChain

    flaky = _Fixed("a", RetryableProviderError("5xx"))
    chain = _ModelChain([flaky, _Fixed("b")])  # type: ignore[list-item]
    for _ in range(3):
        assert (await chain.complete([], [], timeout=1)).content == "b"
    assert flaky.calls == 3  # bekleme yok: her adımda yeniden denenir


async def test_model_chain_all_rate_limited_then_cooled_down_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from artemis.brain.errors import ProviderError, RateLimitedError
    from artemis.tools.plugins import computer as module

    now = [1000.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    first, second = _Fixed("a", RateLimitedError("429")), _Fixed("b", RateLimitedError("429"))
    chain = module._ModelChain([first, second])  # type: ignore[list-item]

    with pytest.raises(RateLimitedError):  # ilk tur: gerçek son hata yükselir
        await chain.complete([], [], timeout=1)
    with pytest.raises(ProviderError, match="hız sınırında") as info:  # sonra hiç istek yok
        await chain.complete([], [], timeout=1)
    assert not isinstance(info.value, RateLimitedError)
    assert (first.calls, second.calls) == (1, 1)

    now[0] += module._COOLDOWN_SECONDS + 1  # bekleme bitince yeniden denenir
    with pytest.raises(RateLimitedError):
        await chain.complete([], [], timeout=1)
    assert (first.calls, second.calls) == (2, 2)


async def test_model_chain_cooldown_counts_from_the_failure_not_the_loop_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from artemis.brain.errors import RateLimitedError
    from artemis.tools.plugins import computer as module

    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])

    class Slow(_Fixed):
        async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Any:
            now[0] += 50.0  # yavaş istek, sonra 429
            return await super().complete(messages, tools, timeout=timeout)

    slow = Slow("a", RateLimitedError("429"))
    chain = module._ModelChain([slow, _Fixed("b")])  # type: ignore[list-item]
    await chain.complete([], [], timeout=1)  # hata t=50'de
    now[0] = module._COOLDOWN_SECONDS + 10  # döngü başından 130, hatadan 80 sn
    await chain.complete([], [], timeout=1)
    assert slow.calls == 1  # hâlâ beklemede


def _chain_env(
    tmp_path: Path, providers: dict[str, str], allow_cloud: bool
) -> tuple[SafetyGate, ToolContext, FakeHost, FakeBackend]:
    names = tuple(providers)
    settings = Settings(
        workspace=tmp_path,
        models={name: model(kind) for name, kind in providers.items()},
        primary_model=names[0],
        computer_use=ComputerUseConfig(observation="screen",
            enabled=True, model=names[0], fallback_models=names[1:], step_delay_seconds=0
        ),
        perception=PerceptionConfig(allow_cloud_screen=allow_cloud),
    )
    context = ToolContext(tmp_path, settings, AuditLog(tmp_path / "audit.jsonl"), turn_id="t1")
    host, backend = FakeHost(), FakeBackend()
    context.services["computer_host"] = host
    context.services["computer_backend"] = backend
    return SafetyGate(discover_tools()), context, host, backend


async def test_cloud_fallback_is_dropped_from_chain_without_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Yalnız ilk model denetlenseydi yerel ilk + bulut yedek izinsiz görüntü alırdı.
    from artemis.tools.plugins import computer as module

    gate, context, host, _ = _chain_env(
        tmp_path, {"local": "ollama", "cloud": "openrouter"}, allow_cloud=False
    )
    built: list[tuple[str, bool]] = []

    class Recording:
        def __init__(
            self, settings: Settings, audit: Any, *, allow_image_fallback: bool = True
        ) -> None:
            built.append((settings.primary_model, allow_image_fallback))

        async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Any:
            from artemis.brain.models import Completion

            return Completion(content=DONE)

    monkeypatch.setattr(module, "ProviderRouter", Recording)
    tool = gate.registry.get("computer_use")
    assert tool is not None
    result = await tool.execute(tool.args_model(goal="x"), context)
    assert built == [("local", False)]  # bulut model zincire hiç girmedi ve image fallback kapalı
    assert host.sessions == 1 and result.data["reason"] == "done"


async def test_all_cloud_models_without_permission_refuse_before_capture(tmp_path: Path) -> None:
    gate, context, host, backend = _chain_env(
        tmp_path, {"a": "openrouter", "b": "openrouter"}, allow_cloud=False
    )
    tool = gate.registry.get("computer_use")
    assert tool is not None
    result = await tool.execute(tool.args_model(goal="x"), context)
    assert "allow_cloud_screen" in result.message
    assert host.sessions == 0 and backend.captures == 0


async def test_approval_skipped_only_when_approval_was_actually_needed(tmp_path: Path) -> None:
    import json

    def events() -> list[str]:
        path = tmp_path / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line)["event"] for line in path.read_text("utf-8").splitlines()]

    # Temiz turda computer_use otomatik kipte zaten SIDE_EFFECT: sorulacak onay yoktu.
    gate, context, *_ = env(tmp_path, mode="auto")
    result = await gate.dispatch(CALL, context, TurnState(), never)
    assert result.status == "ok"
    assert "approval_skipped" not in events()

    # Lekeli turda onay gerekirdi: atlama denetime yazılır.
    gate, context, *_ = env(tmp_path, mode="auto")
    await gate.dispatch(CALL, context, TurnState(tainted=True), never)
    assert "approval_skipped" in events()


async def test_memory_is_shared_within_same_turn_and_reset_for_new_turn(tmp_path: Path) -> None:
    gate, context, _host, _backend, vision = env(
        tmp_path, mode="auto", replies=(click(), DONE, YES, DONE, YES, DONE, YES)
    )
    state = TurnState()  # aynı kullanıcı mesajı = aynı turn_id
    await gate.dispatch(CALL, context, state, never)  # ilk çağrı: tık + done
    await gate.dispatch(CALL, context, state, never)  # aynı mesaj: bellek taşınır
    seen = [str(call[1].content) for call in vision.seen]
    first_prompt_of_second_call = next(
        text for text in seen if "Aynı mesajdaki önceki computer_use çağrısı" in text
    )
    assert "Adım 1: click" in first_prompt_of_second_call
    before = len(vision.seen)
    await gate.dispatch(CALL, context, TurnState(), never)  # yeni mesaj: bellek düşer
    fresh = str(vision.seen[before][1].content)
    assert "Aynı mesajdaki önceki" not in fresh and "Adım 1" not in fresh


async def test_context_user_text_reaches_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from artemis.computer.session import SessionResult
    from artemis.tools.plugins import computer as module

    recorded: dict[str, Any] = {}

    class RecordingSession:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def run(
            self, goal: str, turn_id: str, deadline: float | None, **kwargs: Any
        ) -> SessionResult:
            recorded.update(kwargs)
            return SessionResult("done", "ok", 0, True, "kanıt")

    monkeypatch.setattr(module, "ComputerSession", RecordingSession)
    gate, context, *_ = env(tmp_path)
    context.user_text = "dosyayı sil"
    tool = gate.registry.get("computer_use")
    assert tool is not None
    await tool.execute(tool.args_model(goal="dosyayı sil"), context)
    assert recorded == {"user_text": context.user_text, "earlier_text": ""}
    assert recorded["user_text"] == "dosyayı sil"


def test_only_adr_0039_tools_skip_approval_in_auto_mode() -> None:
    """ADR 0039/0077 + 2026-11-20 kararı: oto onay yalnız bu araçlarda; yenisi izinsiz eklenmez."""
    from artemis.tools.registry import discover_tools

    registry = discover_tools()
    skipping = {
        definition.name
        for definition in registry.definitions()
        if getattr(registry.get(definition.name), "auto_mode_ok", False)
    }
    assert skipping == {
        "computer_use",
        "window_control",
        "screen_read",
        "open_url",
        "app_alias_remember",
        "volume_set",
        "brightness_set",
        "close_application",
        "routine_save",
    }


def test_planner_models_routing_and_privacy_gates(tmp_path: Path) -> None:
    from artemis.tools.plugins.computer import planner_models

    cloud_strong = model("openrouter")
    cloud_cli = model("claude_cli")
    local_mod = model("ollama")
    base = Settings(
        workspace=tmp_path,
        models={
            "fast": model("openrouter"),
            "strong": cloud_strong,
            "cli": cloud_cli,
            "local": local_mod,
        },
        primary_model="fast",
        hard_model="strong",
        perception=PerceptionConfig(allow_cloud_screen=True),
        computer_use=ComputerUseConfig(enabled=True, model="local", fallback_models=("fast",)),
    )
    # Bos planner_model -> hard_model -> primary -> vision_models
    assert planner_models(base) == ("strong", "fast", "local")
    # Acik planner_model en basa gelir; claude_cli goruntu alabildiği icin disarida kalir
    explicit_cloud = base.model_copy(
        update={"computer_use": base.computer_use.model_copy(update={"planner_model": "local"})}
    )
    assert planner_models(explicit_cloud) == ("local", "strong", "fast")
    explicit_cli = base.model_copy(
        update={"computer_use": base.computer_use.model_copy(update={"planner_model": "cli"})}
    )
    assert planner_models(explicit_cli) == ("strong", "fast", "local")
    only_cli = Settings(
        workspace=tmp_path,
        models={"cli": cloud_cli},
        primary_model="cli",
        perception=PerceptionConfig(allow_cloud_screen=True),
    )
    assert planner_models(only_cli) == ()
    # allow_cloud_screen kapalıysa yalnız ollama kalır
    no_cloud = base.model_copy(update={"perception": PerceptionConfig(allow_cloud_screen=False)})
    assert planner_models(no_cloud) == ("local",)
    # work_profile == private iken yalnız ollama kalır
    priv = base.model_copy(update={"work_profile": "private"})
    assert planner_models(priv) == ("local",)


def test_planner_model_setting_validation(tmp_path: Path) -> None:
    speech = ModelConfig(
        provider="openai_compatible",
        endpoint="ep",
        model="tts-1",
        kind="speech",
        input_per_million=0,  # type: ignore[arg-type]
        output_per_million=0,  # type: ignore[arg-type]
    )
    ep = EndpointConfig(base_url="https://api.example.com/v1")
    with pytest.raises(ValidationError):
        Settings(
            workspace=tmp_path,
            models={"main": model("ollama")},
            primary_model="main",
            computer_use=ComputerUseConfig(planner_model="missing"),
        )
    with pytest.raises(ValidationError):
        Settings(
            workspace=tmp_path,
            endpoints={"ep": ep},
            models={"main": model("ollama"), "tts": speech},
            primary_model="main",
            computer_use=ComputerUseConfig(planner_model="tts"),
        )


async def test_computer_use_fails_without_blind_click_or_unimaged_verify_on_image_rejection(
    tmp_path: Path,
) -> None:
    from artemis.brain.errors import MediaRejectedError
    from artemis.brain.models import Completion
    from artemis.brain.router import ProviderRouter
    from artemis.tools.plugins.computer import _ModelChain

    class _RejectingProvider:
        def __init__(self, responses: list[Completion | MediaRejectedError]) -> None:
            self.responses = list(responses)
            self.seen_images: list[bool] = []

        async def complete(self, messages: Any, tools: Any, *, timeout: float) -> Completion:
            self.seen_images.append(any(m.image_png is not None for m in messages))
            item = self.responses.pop(0)
            if isinstance(item, MediaRejectedError):
                raise item
            return item

    # 1) İlk adımda görüntü reddedilirse kör tıklama yapılmaz, oturum success=False ile biter.
    gate, context, _host, backend, _ = env(tmp_path / "s1")
    reject_1 = _RejectingProvider(
        [
            MediaRejectedError(
                "Sağlayıcı medya girdisini kabul etmedi (HTTP 400).", media_kind="image"
            ),
            Completion(content=click()),
        ]
    )
    router_1 = ProviderRouter(
        context.settings.model_copy(update={"primary_model": "vision"}),
        context.audit,
        providers={"vision": reject_1},
        allow_image_fallback=False,
    )
    context.services["computer_provider"] = _ModelChain([router_1])
    res_1 = await gate.dispatch(CALL, context, TurnState(), lambda *_: True)
    assert res_1.success is False
    assert res_1.data["reason"] == "error"
    assert backend.calls == []
    assert reject_1.seen_images == [True]

    # 2) Eylem sonrası doğrulamada görüntü reddedilirse görüntüsüz doğrulama yapılmaz.
    gate_2, context_2, _host_2, backend_2, _ = env(tmp_path / "s2")
    reject_2 = _RejectingProvider(
        [
            Completion(content=click()),
            Completion(content=DONE),
            MediaRejectedError(
                "Sağlayıcı medya girdisini kabul etmedi (HTTP 400).", media_kind="image"
            ),
            Completion(content=YES),
        ]
    )
    router_2 = ProviderRouter(
        context_2.settings.model_copy(update={"primary_model": "vision"}),
        context_2.audit,
        providers={"vision": reject_2},
        allow_image_fallback=False,
    )
    context_2.services["computer_provider"] = _ModelChain([router_2])
    res_2 = await gate_2.dispatch(CALL, context_2, TurnState(), lambda *_: True)
    assert res_2.success is False
    assert res_2.status == "sent"
    assert res_2.data == {"reason": "done", "steps": 1, "verified": False}
    assert len(backend_2.calls) == 1
    assert reject_2.seen_images == [True, True, True]


def test_build_chain_wires_allow_image_fallback_false(tmp_path: Path) -> None:
    from artemis.tools.plugins.computer import _build_chain

    settings = Settings(
        workspace=tmp_path,
        models={"vision": model("ollama")},
        primary_model="vision",
    )
    chain = _build_chain(("vision",), settings, AuditLog(tmp_path / "audit.jsonl"))
    routers = chain._providers
    assert len(routers) == 1
    assert routers[0]._allow_image_fallback is False


def test_named_window_is_picked_only_when_unambiguous() -> None:
    from artemis.tools.plugins.computer import pick_window
    from artemis.tools.system_control import WindowInfo

    def win(number: int, title: str, process: str, active: bool = False) -> WindowInfo:
        return WindowInfo(id=number, title=title, process=process, active=active)

    own = win(1, "Artemis", "Artemis", True)
    brave = win(2, "One Piece 1123 - Brave", "brave")
    mail = win(3, "Gelen Kutusu - Brave", "brave")
    chat = win(4, "WhatsApp", "ApplicationFrameHost")
    windows = [own, mail, brave, chat]

    def picked(goal: str) -> int | None:
        found = pick_window(goal, windows)
        return found.id if found else None

    assert picked("whatsapp ta ayşe sohbetine gir") == 4
    assert picked("tarayıcıda one piece sekmesini aç") == 2
    assert picked("şunu kapat") is None
    assert pick_window("brave de sekmeyi aç", [win(2, "x - Brave", "brave", True), mail]) is None
    paint = win(5, "Adsız - Paint", "mspaint")
    assert pick_window("bi painti öne al", [*windows, paint]) == paint
    # Öndeki uygulama başkaysa ya da adı geçiyorsa "sekme" tarayıcı sanılmaz.
    code = win(6, "main.py - Visual Studio Code", "Code", True)
    assert pick_window("bu sekmeyi kapat", [code, mail]) is None
    assert picked("not defterinde ikinci sekmeye geç") is None
    assert picked("ikinci sekmeye geç") in (2, 3)
    settings = win(7, "Ayarlar", "ApplicationFrameHost")
    assert pick_window("whatsappta ayşe sohbetini aç", [own, settings, chat]) == chat


def test_window_on_the_named_screen_is_picked() -> None:
    from artemis.computer.windows import WindowInfo as Seen
    from artemis.tools.plugins.computer import pick_on_screen

    screens = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
    left, right = (0, 0, 1900, 1000), (1930, 0, 3800, 1000)
    own = Seen(1, "Artemis", "C:\\Artemis.exe", 7, right)
    brave = Seen(2, "One Piece - Brave", "C:\\brave.exe", 8, left)
    claude = Seen(3, "Claude", "C:\\claude.exe", 9, right)
    notes = Seen(4, "a.txt - Not Defteri", "C:\\Notepad.exe", 10, right)

    def picked(goal: str, monitors: list[tuple[int, int, int, int]] = screens) -> int | None:
        found = pick_on_screen(goal, [own, brave, claude, notes], monitors, 7)
        return found.id if found else None

    assert picked("diğer ekranda yeni sohbet aç") == 3  # şimdiki ekran Artemis'inki sayılmaz
    assert picked("İkinci ekrandaki notepad'i kapat") == 4
    assert picked("1. ekranda videoyu başlat") == 2 and picked("soldaki ekrana geç") == 2
    assert picked("sağdaki ekranda ara") == 3 and picked("3. ekranda ara") is None
    assert picked("brave'i diğer ekrana taşı") is None and picked("videoyu tam ekran yap") is None
    assert picked("diğer ekranda ara", screens[:1]) is None


async def test_named_screen_is_worked_on_or_refused(tmp_path: Path) -> None:
    from artemis.computer.windows import WindowInfo as Seen
    from artemis.tools.plugins.computer import _goal_in_front
    from artemis.tools.system_control import SystemOutcome

    class Fake:
        calls: list[tuple[int, str]] = []

        def control_window(self, window_id: int, action: str) -> SystemOutcome:
            self.calls.append((window_id, action))
            return SystemOutcome("ok", "Tamam.")

    async def run(goal: str) -> tuple[Any, Any, list[tuple[int, str]]]:
        gate, context, _, backend, vision = env(tmp_path, mode="auto")
        backend.monitors = lambda: [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]  # type: ignore[method-assign]
        brave = Seen(2, "One Piece - Brave", "brave.exe", -8, (0, 0, 1900, 1000))
        claude = Seen(3, "Claude", "claude.exe", -9, (1930, 0, 3800, 1000))
        backend.visible_windows = lambda: [brave, claude]  # type: ignore[attr-defined]
        context.services["system_control"] = fake = Fake()
        fake.calls = []
        context.user_text = goal
        call = ToolCall(id="c", name="computer_use", arguments={"goal": goal})
        result = await gate.dispatch(call, context, TurnState(), lambda *_: True)
        return result, vision.seen, fake.calls

    _, seen, calls = await run("Diğer ekrandaki yazıya tıkla")
    assert calls == [(3, "focus")] and _goal_in_front("2. ekrana geç") == "öndeki pencereye geç"
    assert "öndeki penceredeki yazıya tıkla" in str(seen[0])  # öne alınınca "diğer" tersine döner
    result, seen, calls = await run("3. ekranda sekmeyi kapat")
    assert not result.success and "O ekranda" in result.message
    assert seen == [] and calls == []  # öndeki pencereye dokunulmadı


async def test_wrong_window_id_falls_back_to_the_window_the_user_named(tmp_path: Path) -> None:
    from artemis.tools.system_control import SystemOutcome, WindowInfo

    class Fake:
        calls: list[tuple[int, str]] = []

        def list_windows(self) -> SystemOutcome:
            paint = WindowInfo(id=13, title="Adsız - Paint", process="mspaint", active=False)
            return SystemOutcome("ok", "1 pencere", windows=(paint,))

        def control_window(self, window_id: int, action: str, *, screen: int | None = None):  # type: ignore[no-untyped-def]
            self.calls.append((window_id, action))
            if window_id != 13:
                return SystemOutcome("error", "Pencere bulunamadı.")
            return SystemOutcome("ok", "Tamam.")

    gate, context, *_ = env(tmp_path, mode="auto")
    context.services["system_control"] = fake = Fake()
    call = ToolCall(id="w", name="window_control", arguments={"window_id": 1, "action": "focus"})
    context.user_text = "şu pencereyi öne al"
    assert not (await gate.dispatch(call, context, TurnState(), lambda *_: True)).success
    context.user_text = "bi painti öne al"
    assert (await gate.dispatch(call, context, TurnState(), lambda *_: True)).success
    assert fake.calls == [(1, "focus"), (1, "focus"), (13, "focus")]
