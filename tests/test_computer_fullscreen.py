""" "Tam ekrana al": küçültme düğmesi atlanır, tam ekran işletim sisteminden doğrulanır."""

from __future__ import annotations

from typing import Any

import pytest
from test_computer_uia import DONE, YES, Env, FakeBackend, act

from artemis.brain.strict_rules import is_minimize_name, minimize_unrequested, wants_fullscreen
from artemis.computer.windows import UiElement

GOAL = "animeyi başlat ve tam ekrana al"
MONITOR = (0, 0, 1920, 1080)


class Browser(FakeBackend):
    """Büyütülmüş tarayıcı; "f" tuşu (çalışıyorsa) tam ekranı açıp kapatır."""

    def __init__(
        self, *, works: bool = True, focused: bool = False, app: str = "brave.exe"
    ) -> None:
        super().__init__()
        self.works, self.full = works, False
        self.foreground = (f"C:\\Apps\\{app}", 100)
        self.items = [
            UiElement(1, "Button", "Küçült", (1700, 0, 40, 30), True, False),
            UiElement(2, "Button", "Oynat", (800, 400, 90, 90), True, False),
            UiElement(3, "Edit", "Yorum yaz", (300, 900, 400, 40), True, focused),
        ]

    def monitors(self) -> list[tuple[int, int, int, int]]:
        return [MONITOR]

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        return 7, (0, 0, 1920, 1080) if self.full else (-8, -8, 1928, 1088)

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        return self.foreground_window()[1]

    def ui_elements(self, hwnd: int) -> list[UiElement]:
        return self.items

    def press_keys(self, keys: tuple[str, ...]) -> None:
        super().press_keys(keys)
        self.full ^= self.works and keys == ("f",)


def pressed(env: Env) -> int:
    return sum("f" in str(call) and "key" in str(call[0]) for call in env.backend.calls)


def click(element: int) -> str:
    return act(type="click_element", element=element)


async def test_done_without_fullscreen_presses_f_and_then_verifies() -> None:
    env = Env(click(2), DONE, DONE, YES, backend=Browser())
    result = await env.run(GOAL)
    assert result.verified is True
    assert pressed(env) == 1 and env.backend.full  # type: ignore[attr-defined]


async def test_fullscreen_already_open_is_not_toggled_off() -> None:
    backend = Browser()
    backend.full = True
    env = Env(DONE, YES, backend=backend)
    assert (await env.run(GOAL)).verified is True
    assert pressed(env) == 0


async def test_success_is_not_claimed_when_the_window_stays_maximised() -> None:
    env = Env(DONE, DONE, YES, DONE, YES, backend=Browser(works=False))
    result = await env.run(GOAL)
    assert result.verified is False and "tam ekran değil" in result.evidence
    assert pressed(env) == 1


async def test_f_is_not_typed_into_a_focused_text_field() -> None:
    env = Env(DONE, YES, DONE, YES, backend=Browser(focused=True))
    assert (await env.run(GOAL)).verified is False
    assert pressed(env) == 0


@pytest.mark.parametrize(
    ("goal", "app"), [("animeyi başlat", "brave.exe"), (GOAL, "notepad.exe")]
)
async def test_other_goals_and_apps_are_left_alone(goal: str, app: str) -> None:
    env = Env(DONE, YES, backend=Browser(app=app))
    assert (await env.run(goal)).verified is True
    assert pressed(env) == 0


async def test_minimize_button_is_skipped_unless_asked() -> None:
    env = Env(click(1), DONE, DONE, YES, backend=Browser())
    assert (await env.run(GOAL)).verified is True
    assert not [c for c in env.backend.calls if c[0] == "click"]
    asked = Env(click(1), DONE, YES, backend=Browser())
    await asked.run("pencereyi küçült")
    assert [c for c in asked.backend.calls if c[0] == "click"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sekmeyi tam ekrana al", True), ("videoyu tam ekran yap", True), ("TAM EKRANA GEÇ", True),
        ("tam ekranda izlemek istiyorum", True), ("animeyi başlat, tam ekran", True),
        ("make it fullscreen", True), ("tam ekran yap ve oynat", True),
        ("tam ekrandan çık", False), ("tam ekran yapma", False), ("tam ekrana alma", False),
        ("tam ekranı kapat", False), ("tam ekran görüntüsü al", False), ("exit fullscreen", False),
        ("animeyi başlat", False), ("tam ekran olan videoyu durdur", False),
    ],
)
def test_wants_fullscreen(text: str, expected: bool) -> None:
    assert wants_fullscreen(text) is expected


def test_minimize_permission() -> None:
    assert is_minimize_name("Küçült") and is_minimize_name("Minimize")
    assert not is_minimize_name("Mini oynatıcı")
    for text in ("brave'i küçült", "simge durumuna al", "pencereyi aşağı al", "minimize it"):
        assert minimize_unrequested("x", text) is None, text
    for text in (GOAL, "pencereyi küçültme"):
        assert minimize_unrequested("x", text) is not None, text


def test_minimize_hint_names_the_shortcut() -> None:
    reason: Any = minimize_unrequested(GOAL, GOAL)
    assert '"f"' in reason
