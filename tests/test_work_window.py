"""Bilgisayar kullanımının penceresi ve ekranı (ADR 0103): iki sahte ekran, gerçek pencere yok."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from test_computer_tool import env

from artemis.brain.models import ToolCall
from artemis.computer.windows import WindowInfo as Seen
from artemis.computer.work_window import (
    NoWindow,
    Target,
    choose_target,
    read_place,
    screen_keeper,
)
from artemis.safety.gate import TurnState
from artemis.tools.system_control import SystemOutcome, WindowInfo

SCREENS = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
ON = {1: (0, 0, 1900, 1000), 2: (1930, 0, 3800, 1000)}
BRAVE = Seen(2, "One Piece - Brave", "C:\\brave.exe", -8, ON[1])
CLAUDE = Seen(3, "Claude", "C:\\claude.exe", -9, ON[2])
DISCORD = Seen(4, "Discord", "C:\\Discord.exe", -10, ON[2])
OWN = Seen(1, "Artemis", "C:\\Artemis.exe", os.getpid(), ON[2])


class Desktop:
    """Hem arka uç hem pencere hizmeti; üstteki pencere önce."""

    def __init__(self, *windows: Seen, minimized: tuple[Seen, ...] = ()) -> None:
        self.windows, self.minimized = list(windows), list(minimized)
        self.calls: list[tuple[int, str, int | None]] = []
        self.refuse: set[tuple[int, str]] = set()
        self.screens = list(SCREENS)

    def monitors(self) -> list[tuple[int, int, int, int]]:
        return self.screens

    def visible_windows(self) -> list[Seen]:
        return self.windows

    def list_windows(self) -> SystemOutcome:
        everything = [*self.windows, *self.minimized]
        return SystemOutcome("ok", "", windows=tuple(
            WindowInfo(w.hwnd, w.title, w.exe.rsplit("\\", 1)[-1][:-4], index == 0)
            for index, w in enumerate(everything)
        ))

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        return self.windows[0].hwnd, self.windows[0].rect

    def foreground_process(self) -> tuple[str, int]:
        return self.windows[0].exe, self.windows[0].pid

    def control_window(
        self, window_id: int, action: str, *, screen: int | None = None
    ) -> SystemOutcome:
        self.calls.append((window_id, action, screen))
        if (window_id, action) in self.refuse:
            return SystemOutcome("error", "olmadı")
        found = next(w for w in [*self.windows, *self.minimized] if w.hwnd == window_id)
        self.windows = [w for w in self.windows if w.hwnd != window_id]
        rect = ON[screen] if screen else found.rect
        self.windows.insert(0, Seen(found.hwnd, found.title, found.exe, found.pid, rect))
        return SystemOutcome("ok", "")


async def pick(goal: str, screen: int, desktop: Desktop) -> Target:
    return await choose_target(goal, screen, desktop, desktop)  # type: ignore[arg-type]


async def test_the_chosen_screen_wins_over_the_front_window() -> None:
    # 2026-12-25: önde 2. ekrandaki Claude vardı, "One Piece sekmesi" onun yazı alanında arandı.
    for goal in ("One Piece sekmesini aç", "animeyi başlat", "aşağı kaydır", "tarayıcıda ara"):
        found = await pick(goal, 1, Desktop(CLAUDE, DISCORD, BRAVE, OWN))
        assert found.window is not None and found.window.id == 2, goal
        assert found.screen == 1 and not found.move and found.goal == goal


async def test_an_app_on_the_other_screen_or_minimized_is_pulled() -> None:
    found = await pick("Discord'da sesi kapat", 1, Desktop(BRAVE, CLAUDE, DISCORD))
    assert found.window is not None and (found.window.id, found.move, found.screen) == (4, True, 1)
    found = await pick("Brave'de yeni sekme aç", 2, Desktop(CLAUDE, minimized=(BRAVE,)))
    assert found.window is not None and (found.window.id, found.move) == (2, True)
    # Aynı uygulamanın seçilen ekrandaki penceresi varken öbürü taşınmaz.
    second = Seen(5, "One Piece 2 - Brave", "C:\\brave.exe", -8, ON[2])
    found = await pick("Brave'de One Piece sekmesini aç", 2, Desktop(BRAVE, second))
    assert found.window is not None and (found.window.id, found.move) == (5, False)


async def test_the_sentence_overrides_the_setting_and_an_empty_screen_refuses() -> None:
    found = await pick("2. ekranda yukarı kaydır", 1, Desktop(BRAVE, CLAUDE))
    assert found.window is not None and (found.window.id, found.screen) == (3, 2)
    assert found.goal == "öndeki pencerede yukarı kaydır"
    for goal, screen in (("aşağı kaydır", 2), ("3. ekranda ara", 0), ("diğer ekranda ara", 1)):
        with pytest.raises(NoWindow, match="O ekranda"):
            await pick(goal, screen, Desktop(BRAVE, OWN))


async def test_an_unreadable_window_list_is_not_an_empty_screen() -> None:
    desktop = Desktop(CLAUDE, BRAVE)
    desktop.list_windows = lambda: SystemOutcome("error", "zaman aşımı")  # type: ignore[method-assign]
    with pytest.raises(NoWindow, match="okuyamadım"):
        await pick("Paint'te kare çiz", 2, desktop)
    assert (await pick("Paint'te kare çiz", 0, desktop)).window is None


async def test_without_a_screen_the_front_window_stays() -> None:
    for goal in ("aşağı kaydır", "gelen videoyu oynat", "yeni sekme aç"):
        assert (await pick(goal, 0, Desktop(CLAUDE, BRAVE))).window is None, goal
    desktop = Desktop(CLAUDE, BRAVE)
    desktop.screens = SCREENS[:1]  # seçilen ekran çıkarılmış: iş durmaz, eski davranış
    found = await pick("aşağı kaydır", 2, desktop)
    assert found.window is None and found.screen == 0


@pytest.mark.parametrize(
    ("goal", "index", "rest", "moved"),
    [
        ("Brave'i 2. ekrana taşı", 2, "", "Brave'i"),
        ("Pet'i ikinci ekrana sürükler misin?", 2, "", "Pet'i"),
        ("Bunu diğer ekrana al ve animeyi başlat", 2, "animeyi başlat", "Bunu"),
        ("Animeyi durdur, sonra Discord'u 1. ekrana çek", 1, "Animeyi durdur", "Discord'u"),
        ("soldaki ekrana geç", 1, "", None),
        ("2. ekranda ara", 2, "öndeki pencerede ara", None),
        ("İkinci ekrandaki yazıya tıkla", 2, "öndeki penceredeki yazıya tıkla", None),
        ("Brave'i aç ve 2. ekrana al", 2, "Brave'i aç", "Brave'i aç"),
        ("1. ekrandaki Brave'i 2. ekrana al", 2, "", "1. ekrandaki Brave'i"),
        ("brave i sagdaki monitore tasi", 2, "", "brave i"),
        ("2.monitörde ara", 2, "öndeki pencerede ara", None),
        ("4 numaralı ekranı aç", None, "", None),
        ("videoyu tam ekrana al", None, "", None),
    ],
)
def test_screen_words(goal: str, index: int | None, rest: str, moved: str | None) -> None:
    place = read_place(goal, SCREENS, 1)
    if index is None:
        assert place is None
    else:
        assert place is not None and (place.index, place.rest, place.moved) == (index, rest, moved)


async def test_move_requests() -> None:
    found = await pick("Brave'i 2. ekrana al", 0, Desktop(CLAUDE, BRAVE))
    assert found.window is not None and (found.window.id, found.move, found.goal) == (2, True, "")
    found = await pick("Bunu diğer ekrana al", 0, Desktop(BRAVE, CLAUDE))
    assert found.window is not None and (found.window.id, found.screen) == (2, 2)
    found = await pick("One Piece sekmesini 2. ekrana al", 0, Desktop(CLAUDE, BRAVE))
    assert found.goal == "One Piece sekmesini aç"
    # Cümlede "ve" varken önceki cümlecikteki uygulama taşınır, öndeki değil.
    found = await pick("Brave'i aç ve 2. ekrana al", 0, Desktop(CLAUDE, BRAVE))
    assert found.window is not None and (found.window.id, found.move) == (2, True)
    for words in ("Pet'i", "peti", "Şu petini"):
        assert (await pick(f"{words} ikinci ekrana sürükler misin", 1, Desktop(BRAVE))).pet == 2
    shop = Seen(6, "Pet shop - Brave", "C:\\brave.exe", -8, ON[1])
    found = await pick("Pet shop sekmesini 2. ekrana al", 0, Desktop(shop))
    assert not found.pet and found.window is not None and found.window.id == 6
    # Petin gideceği ekran kalan işin ekranı değildir; iş seçilen ekranda ve denetimli sürer.
    found = await pick("Peti 2. ekrana al, sonra videoyu başlat", 1, Desktop(CLAUDE, BRAVE))
    assert found.window is not None
    assert (found.pet, found.screen, found.window.id, found.goal) == (2, 1, 2, "videoyu başlat")
    with pytest.raises(NoWindow, match="Spotify"):  # öndeki pencere onun yerine taşınmaz
        await pick("Spotify'ı 2. ekrana al", 0, Desktop(BRAVE, CLAUDE))


async def run(tmp_path: Path, goal: str, desktop: Desktop, **services: Any) -> tuple[Any, Any]:
    gate, context, _, backend, vision = env(tmp_path, mode="auto")
    for name in ("monitors", "visible_windows", "foreground_window", "foreground_process"):
        setattr(backend, name, getattr(desktop, name))
    context.services.update(system_control=desktop, **services)
    context.user_text = goal
    call = ToolCall(id="c", name="computer_use", arguments={"goal": goal})
    return await gate.dispatch(call, context, TurnState(), lambda *_: True), vision.seen


async def test_the_tool_moves_works_or_refuses(tmp_path: Path) -> None:
    desktop = Desktop(BRAVE, CLAUDE)
    _, seen = await run(tmp_path, "Diğer ekrandaki yazıya tıkla", desktop)
    assert desktop.calls[0] == (3, "focus", None)
    assert "öndeki penceredeki yazıya tıkla" in str(seen[0])  # öne alınınca "diğer" ters döner

    desktop = Desktop(CLAUDE, BRAVE)
    result, seen = await run(tmp_path, "Brave'i 2. ekrana al", desktop)
    assert result.success and seen == []
    assert desktop.calls == [(2, "move_to_screen", 2), (2, "focus", None)]

    desktop = Desktop(CLAUDE, BRAVE)
    desktop.refuse = {(2, "move_to_screen")}
    result, seen = await run(tmp_path, "Brave'i 2. ekrana al ve animeyi başlat", desktop)
    assert not result.success and "2. ekrana alamadım" in result.message and seen == []

    desktop = Desktop(BRAVE, CLAUDE)
    result, seen = await run(tmp_path, "3. ekranda sekmeyi kapat", desktop)
    assert not result.success and "O ekranda" in result.message
    assert seen == [] and desktop.calls == []  # öndeki pencereye dokunulmadı


async def test_the_pet_moves_by_code_and_dragging_is_refused(tmp_path: Path) -> None:
    states: list[tuple[str, str]] = []
    goal = "Pet'i ikinci ekrana sürükler misin?"
    result, seen = await run(
        tmp_path, goal, Desktop(BRAVE), desktop_state=lambda *state: states.append(state)
    )
    assert result.success and seen == [] and states == [("pet_screen", "2")]
    result, _ = await run(tmp_path, goal, Desktop(BRAVE))
    assert not result.success and "masaüstü" in result.message
    result, seen = await run(tmp_path, "dosyayı masaüstüne sürükle", Desktop(BRAVE))
    assert not result.success and "sürükleyemiyorum" in result.message and seen == []
    _, seen = await run(tmp_path, "sürükleyici bir film bul", Desktop(BRAVE))
    assert seen


async def test_the_front_window_is_kept_on_the_chosen_screen() -> None:
    desktop = Desktop(BRAVE, CLAUDE)
    target = await pick("aşağı kaydır", 1, desktop)
    keep = screen_keeper(target, desktop, desktop)  # type: ignore[arg-type]
    assert keep is not None
    assert await keep() is None and desktop.calls == []

    desktop.windows = [CLAUDE, BRAVE]  # kullanıcı öbür ekranda tıkladı: Brave geri öne gelir
    assert await keep() is None and desktop.calls == [(2, "focus", None)]

    desktop.calls = []
    opened = Seen(9, "Steam", "C:\\steam.exe", -11, ON[2])  # iş sırasında açıldı: ekrana çekilir
    desktop.windows.insert(0, opened)
    assert await keep() is None
    assert desktop.calls == [(9, "move_to_screen", 1), (9, "focus", None)]

    desktop.calls = []
    desktop.windows[0] = Seen(9, "Steam", "C:\\steam.exe", -11, ON[2])  # kullanıcı taşıdı
    assert await keep() is None and desktop.windows[0].rect == ON[1]
    assert desktop.calls == [(9, "move_to_screen", 1), (9, "focus", None)]

    # Taşınamayan yeni pencereye girdi gitmez, çalışılan pencereye dönülür.
    desktop.windows.insert(0, Seen(10, "Görev çubuğu", "C:\\explorer.exe", -13, ON[2]))
    desktop.refuse = {(10, "move_to_screen")}
    assert await keep() is None and desktop.windows[0].hwnd == 9

    # İş çalışılan pencereyi kapattıysa aynı ekrandaki sıradakine geçilir.
    desktop.windows = [CLAUDE, BRAVE]
    desktop.refuse = {(9, "focus")}
    assert await keep() is None and desktop.windows[0].hwnd == 2

    desktop.windows = [CLAUDE, BRAVE]
    desktop.refuse = {(2, "focus")}
    assert "seçtiğin ekranda değil" in (await keep() or "")
    desktop.windows.insert(0, Seen(12, "Ara", "C:\\SearchHost.exe", -12, ON[2]))
    assert await keep() is None  # başlat araması işin parçası
    assert screen_keeper(Target("x"), desktop, desktop) is None  # type: ignore[arg-type]
