"""Tek cevapta devam adımı (ADR 0106): çağrı azalır, hiçbir kapı atlanmaz."""

from __future__ import annotations

import json
from typing import Any

import pytest

from artemis.computer.actions import COMPACT_ADDENDUM, action_schema, parse_action
from artemis.computer.session import ComputerSession
from artemis.computer.windows import UiElement
from tests.test_computer_uia import DONE, OWN_PID, YES, Env, FakeBackend, act

BROWSER = ("C:\\Program Files\\Brave\\brave.exe", 100)
TEXT = {"type": "type", "text": "merhaba"}
ENTER = {"type": "key", "keys": "enter"}


class Field(FakeBackend):
    """Bir yazı alanı ve bir düğme; odak alanda (`focus`) olabilir."""

    def __init__(self, *, focus: str = "Edit", exe: tuple[str, int] = BROWSER) -> None:
        super().__init__(elements=[
            UiElement(1, focus, "Arama", (0, 0, 10, 10), True, True),
            UiElement(2, "Button", "Ara", (20, 0, 10, 10), True, False),
            UiElement(3, "Document", "Sayfa", (0, 20, 320, 220), True, False),
        ])
        self.foreground = exe


def click_then(*then: dict[str, Any], **extra: Any) -> str:
    return act(type="click_element", element=1, then=list(then), **extra)


def address(*then: dict[str, Any]) -> str:
    return act(type="key", keys="ctrl+l", then=list(then))


def dropped(env: Env) -> list[str]:
    return [event["reason"] for event in env.audit.named("computer_follow_dropped")]


async def test_a_follow_up_needs_no_second_model_call() -> None:
    env = Env(click_then(TEXT), DONE, YES, backend=Field())
    result = await env.run("arama kutusuna merhaba yaz")
    assert result.reason == "done"
    assert ("type", "merhaba") in env.backend.calls
    assert len(env.provider.seen) == 3  # tıkla+yaz, bitti, doğrulama
    assert len(env.audit.named("computer_step")) == 2  # her adım denetimde ayrı durur


async def test_the_address_bar_takes_one_call() -> None:
    env = Env(address({"type": "type", "text": "youtube.com"}, ENTER), DONE, YES, backend=Field())
    await env.run("youtube.com adresine git")
    assert [c for c in env.backend.calls if c[0] in ("keys", "type")] == [
        ("keys", ("ctrl", "l")), ("type", "youtube.com"), ("keys", ("enter",)),
    ]
    assert len(env.provider.seen) == 3
    assert env.approvals  # enter bu kipte yine sorulur


@pytest.mark.parametrize("step", [
    ENTER, {"type": "key", "keys": "delete"}, {"type": "key", "keys": "space"},
    {"type": "key", "keys": "alt+f4"}, {**TEXT, "sensitive": True},
])
async def test_a_sensitive_step_goes_back_to_the_model(step: dict[str, Any]) -> None:
    # Otomatik kipte bile: onay sorulmadığı yerde zincir "gönder"i körlemesine basamaz.
    env = Env(click_then(step), DONE, YES, backend=Field(), mode="auto")
    await env.run("arama kutusuna merhaba yaz")
    assert [c[0] for c in env.backend.calls if c[0] in ("keys", "type")] == []
    assert dropped(env) == ["tek başına karar ister"]


async def test_enter_is_only_for_a_browser() -> None:
    backend = Field(exe=("C:\\App\\app.exe", 100))
    env = Env(address(TEXT, ENTER), DONE, YES, backend=backend, mode="auto")
    await env.run("arama kutusuna merhaba yaz")
    assert ("keys", ("enter",)) not in env.backend.calls
    assert dropped(env) == ["tek başına karar ister"]


@pytest.mark.parametrize("elements", [
    # Sayfa ctrl+l'yi yakaladı: odak sayfadaki alanda.
    [("Edit", "Mesaj", (0, 40, 90, 10), True), ("Document", "Sayfa", (0, 20, 320, 220), False)],
    # Adres çubuğu olmayan uygulama penceresi.
    [("Edit", "Mesaj", (0, 5, 90, 10), True), ("Document", "Sayfa", (0, 0, 320, 240), False)],
    # Yalnız sayfadaki küçük çerçeve listede.
    [("Edit", "Mesaj", (0, 5, 90, 10), True), ("Document", "Çerçeve", (0, 20, 90, 90), False)],
    [("Edit", "Mesaj", (0, 5, 90, 10), True)],
])
async def test_a_field_that_may_be_on_the_page_gets_no_text(
    elements: list[tuple[str, str, tuple[int, int, int, int], bool]]
) -> None:
    backend = Field()
    backend.elements = [
        UiElement(n, kind, name, rect, True, focused)
        for n, (kind, name, rect, focused) in enumerate(elements, 1)
    ]
    env = Env(address(TEXT, ENTER), DONE, YES, backend=backend, mode="auto")
    await env.run("adrese git")
    assert [c for c in env.backend.calls if c[0] in ("keys", "type")] == [("keys", ("ctrl", "l"))]
    assert dropped(env) == ["odak adres çubuğunda değil"]


@pytest.mark.parametrize(("focused", "why"), [
    (("Document", "Sayfa", (0, 0, 320, 240)), "odakta yazı alanı yok"),  # Gmail'de "#" siler
    (("Edit", "<parola>", (0, 0, 10, 10)), "tek başına karar ister"),
    (("Edit", "Taslak", (0, 60, 90, 10)), "odak başka alanda"),
])
async def test_typing_only_follows_into_the_clicked_field(
    focused: tuple[str, str, tuple[int, int, int, int]], why: str
) -> None:
    backend = Field()
    clicked = backend.click

    def click(*args: Any) -> None:
        clicked(*args)
        backend.elements = [UiElement(1, *focused, True, True)]

    backend.click = click  # type: ignore[method-assign]
    env = Env(click_then(TEXT), DONE, YES, backend=backend, mode="auto")
    await env.run("arama kutusuna merhaba yaz")
    assert ("type", "merhaba") not in env.backend.calls
    assert dropped(env) == [why]


async def test_enter_is_not_pressed_after_blocked_typing() -> None:
    env = Env(address(TEXT, ENTER), DONE, YES, backend=Field(), mode="auto")
    acted = ComputerSession._act

    async def act_once(self: Any, action: Any, *args: Any) -> Any:
        if action.type == "type":
            return "pencere taşındı"
        return await acted(self, action, *args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ComputerSession, "_act", act_once)
        await env.run("adrese git")
    assert ("keys", ("enter",)) not in env.backend.calls
    assert len(env.provider.seen) == 3  # engelden sonra karar modele döndü


async def test_no_text_field_in_focus_drops_the_typing() -> None:
    env = Env(click_then(TEXT), DONE, YES, backend=Field(focus="Button"))
    await env.run("arama kutusuna merhaba yaz")
    assert ("type", "merhaba") not in env.backend.calls
    assert dropped(env) == ["odakta yazı alanı yok"]


async def test_another_window_drops_the_rest() -> None:
    backend = Field()
    clicked = backend.click

    def click(*args: Any) -> None:
        clicked(*args)
        backend.window = (8, backend.window[1])

    backend.click = click  # type: ignore[method-assign]
    env = Env(click_then(TEXT), DONE, YES, backend=backend)
    await env.run("arama kutusuna merhaba yaz")
    assert ("type", "merhaba") not in env.backend.calls
    assert dropped(env) == ["pencere değişti"]


async def test_another_page_drops_the_rest() -> None:
    backend = Field()
    titles = iter(["Ana sayfa"])
    backend.window_title = lambda hwnd: next(titles, "Ödeme")  # type: ignore[attr-defined]
    env = Env(click_then(TEXT), DONE, YES, backend=backend)
    await env.run("arama kutusuna merhaba yaz")
    assert ("type", "merhaba") not in env.backend.calls
    assert dropped(env) == ["sayfa değişti"]


async def test_a_declared_sensitive_enter_is_not_chained() -> None:
    env = Env(address(TEXT, {**ENTER, "sensitive": True}), DONE, YES, backend=Field(), mode="auto")
    await env.run("adrese git")
    assert ("keys", ("enter",)) not in env.backend.calls
    assert dropped(env) == ["tek başına karar ister"]


async def test_a_blocked_first_step_starts_no_chain() -> None:
    env = Env(act(type="click_element", element=9, then=[TEXT]), DONE, YES, backend=Field())
    await env.run("arama kutusuna merhaba yaz")
    assert ("type", "merhaba") not in env.backend.calls


@pytest.mark.parametrize("then", [
    [{"type": "click_element", "element": 2}], [{"type": "done", "text": "x"}],
    [TEXT, TEXT, TEXT], [{"type": "type"}], [{**TEXT, "then": [ENTER]}],
])
def test_only_two_plain_steps_can_follow(then: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError):
        parse_action(act(type="click_element", element=1, then=then))


def test_done_cannot_carry_steps() -> None:
    with pytest.raises(ValueError):
        parse_action(act(type="done", text="Bitti", then=[TEXT]))


@pytest.mark.parametrize("strict", [True, False])
def test_local_models_keep_the_prompt_they_were_trained_on(strict: bool) -> None:
    env = Env()
    session = ComputerSession(
        provider=env.provider, backend=env.backend, approve=env._approve, audit=env.audit,
        config=env.config, own_pid=OWN_PID, stop=env.stop, on_step=env.steps.append,
        provider_timeout=15.0, strict=strict,
    )
    assert (COMPACT_ADDENDUM in session._system_prompt_for("hybrid", False)) is not strict
    assert '"then"' not in json.dumps(action_schema())
