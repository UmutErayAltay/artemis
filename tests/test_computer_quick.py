"""Modelsiz yol (ADR 0104): sık komutlar koddan yapılır, sonucu Windows'tan okunur."""

from __future__ import annotations

import sys
from typing import Any

import pytest
from test_computer_uia import DONE, YES, Env, FakeBackend, act

from artemis.computer.quick import find_tab, media_request, read_quick, shows_tab
from artemis.computer.windows import UiElement, media_playing

TABS = ("YouTube", "One Piece 1095. Bölüm izle - Ses çalıyor", "GitHub", "Rick and Morty | YouTube")


def tab(number: int, name: str, y: int = 0) -> UiElement:
    return UiElement(number, "TabItem", name, (number * 200, y, 190, 40), True, False)


def strip() -> list[UiElement]:
    return [*(tab(n, name) for n, name in enumerate(TABS, 1)), tab(9, "Sayfanın sekmesi", 500)]


@pytest.mark.parametrize(
    ("goal", "kinds", "rest"),
    [
        ("3. sekmeye geç", ["tab"], False),
        ("Brave'de sağdan 4. sekmeyi açın.", ["tab"], False),
        ("brave de açık olan en sağdan 4. sekmeyi aç", ["tab"], False),
        ("Şimdi One Piece animesinin sekmesini aç.", ["tab"], False),
        ("Brave'de açık olan One Piece sekmesini açıp oradan animeyi başlatır mısın?",
         ["tab", "play"], False),
        ("One Piece sekmesini aç, ardından animeyi başlat ve tam ekrana al",
         ["tab", "play", "fullscreen"], False),
        ("Animeyi başlatıp tam ekran alsana.", ["play", "fullscreen"], False),
        ("Tam Ekranı Al", ["fullscreen"], False),
        ("Animeyi tam ekrana alır mısın?", ["fullscreen"], False),
        ("tam ekrandan çık", ["windowed"], False),
        ("Tarayıcıda yeni bir sekme aç.", ["new_tab"], False),
        ("yeni sekmeyi açar mısın?", ["new_tab"], False),
        ("sonraki sekmeye geç", ["title_key"], False),
        ("biraz aşağı kaydır", ["page_key"], False),
        ("sayfanın en altına in", ["page_key"], False),
        ("geri dön", ["title_key"], False),
        # Baştaki kalıp koddan, gerisi modelden.
        ("One Piece sekmesini aç ve yorumlara bak", ["tab"], True),
        ("Son Sekme'ye Tıkla", ["tab"], False),
        ("videoya başla", ["play"], False),
        ("Barajıdaki One Piece sekmesine tıklasana", ["tab"], False),
        # İngilizce
        ("Go to the third tab.", ["tab"], False),
        ("click on tab 3", ["tab"], False),
        ("Open the One Piece tab, then play the anime", ["tab", "play"], False),
        ("could you open a new tab please", ["new_tab"], False),
        ("switch to the next tab", ["title_key"], False),
        ("go full screen", ["fullscreen"], False),
        ("exit full screen", ["windowed"], False),
        ("scroll down a bit", ["page_key"], False),
        ("go back", ["title_key"], False),
        ("open the other tab", [], True),
        ("close the tab", [], True),
        # Kalıp dışı: tümü modelin.
        ("Şimdi izleye tıkla", [], True),
        ("YouTube'u yeni sekmede aç", [], True),
        ("yeni bir YouTube sekmesi aç", [], True),
        ("diğer sekmeyi aç", [], True),
        ("sol sekmeye geç", [], True),
        ("2 sekme aç", [], True),
        ("3 sekmeye geç", ["tab"], False),
        ("en üste çık", ["page_key"], False),
        ("One Piece sekmesini aç. Animeyi başlat.", ["tab", "play"], False),
        ("3. sekmeyi kapat", [], True),
        ("tam ekran yapma", [], True),
        ("animeyi başlatma", [], True),
        ("geri al", [], True),
        ("sesi biraz yukarı", [], True),
        ("Rick neden kendini turşuya dönüştürdü videosunu aç", [], True),
    ],
)
def test_reading_the_command(goal: str, kinds: list[str], rest: bool) -> None:
    steps, left = read_quick(goal)
    assert ([step.kind for step in steps], left) == (kinds, rest)


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("ikinci sekmeye geç", 2), ("sağdan 2. sekmeyi aç", 3), ("son sekmeye geç", 4),
        ("en soldaki sekmeye geç", 1), ("7. sekmeyi aç", None), ("one piece sekmesini aç", 2),
        ("YouTube sekmesini aç", 1),  # "… - YouTube" değil, adı yalnız YouTube olan
        ("Netflix sekmesini aç", None),
        ("go to the 2nd tab from the right", 3), ("open the last tab", 4),
        ("switch to the one piece tab", 2),
    ],
)
def test_finding_the_tab(goal: str, expected: int | None) -> None:
    found = find_tab(read_quick(goal)[0][0], strip())
    assert (found.id if found else None) == expected


def test_window_title_shows_which_tab_is_open() -> None:
    assert shows_tab("One Piece 1095. Bölüm izle - Brave", TABS[1])
    assert not shows_tab("GitHub - Brave", TABS[1])
    assert not shows_tab(None, TABS[1]) and not shows_tab("", TABS[1])


@pytest.mark.parametrize(
    ("goal", "action"),
    [
        ("Brave'deki videoyu durdur.", ("pause", "video")), ("durdur", ("pause", "auto")),
        ("animeyi duraklatır mısın", ("pause", "video")),
        ("animeyi devam ettir", ("play", "video")),
        ("devam et", None), ("animeyi başlat", None), ("indirmeyi durdur", None),
        ("videoyu durdurma", None), ("videoyu durdur ve sekmeyi kapat", None),
    ],
)
def test_media_requests(goal: str, action: tuple[str, str] | None) -> None:
    assert media_request(goal) == action


class Browser(FakeBackend):
    """Sekme tıklaması başlığı, "f" tam ekranı, "Oynat" düğmesi videoyu değiştirir."""

    def __init__(self, *, dead: bool = False, app: str = "brave.exe") -> None:
        play = UiElement(20, "Button", "Oynat", (800, 400, 90, 90), True, False)
        super().__init__([*strip(), play], (f"C:\\Apps\\{app}", 100))
        self.dead, self.full, self.playing = dead, False, False
        self.title = "GitHub"
        self.monitor_rects = [(0, 0, 1920, 1080)]

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        return 7, (0, 0, 1920, 1080) if self.full else (-8, -8, 1928, 1088)

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        return self.foreground_window()[1]

    def window_title(self, hwnd: int) -> str:
        return f"{self.title} - Brave"

    def media_playing(self, *, wait: float = 4.0) -> bool | None:
        return self.playing

    def click(self, x: int, y: int, *args: Any, **kwargs: Any) -> None:
        super().click(x, y, *args, **kwargs)
        if self.dead:
            return
        for item in self.elements:
            left, top, width, height = item.rect
            if left <= x < left + width and top <= y < top + height:
                if item.kind == "TabItem":
                    self.title = item.name.removesuffix(" - Ses çalıyor")
                elif item.name == "Oynat":
                    self.playing = True

    def press_keys(self, keys: tuple[str, ...]) -> None:
        super().press_keys(keys)
        if self.dead:
            return
        if keys == ("f",):
            self.full = not self.full
        elif keys == ("ctrl", "t"):
            self.elements.append(tab(5, "Yeni Sekme"))
            self.title = "Yeni Sekme"
        elif keys == ("pagedown",):
            self.elements[-1] = UiElement(20, "Button", "Oynat", (800, 90, 90, 90), True, False)


def keys(env: Env) -> list[Any]:
    return [call for call in env.backend.calls if "key" in str(call[0])]


@pytest.mark.parametrize(
    "goal",
    [
        "One Piece sekmesini aç", "2. sekmeye geç", "tam ekrana al", "yeni sekme aç",
        "aşağı kaydır", "One Piece sekmesini açıp tam ekran yap",
    ],
)
@pytest.mark.parametrize("observation", ["uia", "hybrid"])
async def test_common_commands_never_call_the_model(goal: str, observation: str) -> None:
    env = Env(DONE, backend=Browser(), observation=observation)
    result = await env.run(goal)
    assert result.verified is True and result.steps >= 1
    assert env.provider.seen == []


async def test_already_fullscreen_is_not_toggled_off() -> None:
    backend = Browser()
    backend.full = True
    env = Env(DONE, backend=backend)
    assert (await env.run("tam ekrana al")).verified is True
    assert keys(env) == [] and env.provider.seen == []


async def test_leaving_fullscreen_presses_f() -> None:
    backend = Browser()
    backend.full = True
    assert (await Env(DONE, backend=backend).run("tam ekrandan çık")).verified is True
    assert backend.full is False


async def test_model_starts_the_video_and_code_finishes() -> None:
    """Model yalnız "Oynat"ı bulur; bitti demesi ve doğrulama turu beklenmez."""
    env = Env(act(type="click_element", element=20), DONE, YES, backend=Browser())
    result = await env.run("One Piece sekmesini açıp animeyi başlat ve tam ekrana al")
    assert result.verified is True and len(env.provider.seen) == 1
    assert env.backend.full and env.backend.playing  # type: ignore[attr-defined]


async def test_a_video_already_playing_elsewhere_proves_nothing() -> None:
    backend = Browser()
    backend.playing = True
    env = Env(act(type="click_element", element=20), DONE, YES, backend=backend)
    assert (await env.run("animeyi başlat")).verified is True
    assert len(env.provider.seen) == 3


async def test_a_tab_that_does_not_open_is_left_to_the_model() -> None:
    env = Env(DONE, YES, backend=Browser(dead=True))
    await env.run("One Piece sekmesini aç")
    assert len(env.provider.seen) == 2


@pytest.mark.parametrize("goal", ["yeni sekme aç", "geri dön", "aşağı kaydır"])
async def test_unseen_result_is_reported_and_not_repeated(goal: str) -> None:
    env = Env(DONE, YES, backend=Browser(dead=True))
    result = await env.run(goal)
    assert result.reason == "done" and result.verified is False
    assert len(keys(env)) == 1 and env.provider.seen == []


@pytest.mark.parametrize(
    ("goal", "app"),
    [("2. sekmeye geç", "notepad.exe"), ("Chrome'da 2. sekmeye geç", "brave.exe")],
)
async def test_other_windows_are_left_to_the_model(goal: str, app: str) -> None:
    env = Env(DONE, YES, backend=Browser(app=app))
    await env.run(goal)
    assert env.backend.calls == [] and len(env.provider.seen) == 2


async def test_f_is_not_typed_into_a_text_field() -> None:
    backend = Browser()
    backend.elements.append(UiElement(21, "Edit", "Yorum", (300, 900, 400, 40), True, True))
    env = Env(DONE, YES, backend=backend)
    await env.run("tam ekrana al")
    assert keys(env) == []


async def test_work_after_an_unseen_key_goes_to_the_model() -> None:
    env = Env(DONE, YES, backend=Browser(dead=True))
    await env.run("geri dön ve 2. bölümü aç")
    assert len(keys(env)) == 1 and len(env.provider.seen) == 2


async def test_a_ticking_clock_is_not_a_scroll() -> None:
    class Clock(Browser):
        def press_keys(self, keys: tuple[str, ...]) -> None:
            FakeBackend.press_keys(self, keys)
            self.elements.append(UiElement(22, "Text", "12:41", (900, 700, 60, 20), False, False))

    assert (await Env(DONE, backend=Clock()).run("aşağı kaydır")).verified is False


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell yalnız Windows'ta")
def test_media_wait_reaches_the_script() -> None:
    import base64
    from types import SimpleNamespace

    seen: list[str] = []

    def runner(command: list[str], **_: Any) -> Any:
        seen.append(base64.b64decode(command[-1]).decode("utf-16-le"))
        return SimpleNamespace(returncode=0, stdout="idle\r\n")

    assert media_playing(runner, wait=1.5) is False
    assert seen[0].startswith("$waitMs = 1500\n")
