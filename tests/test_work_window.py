"""Bilgisayar kullanımının penceresi ve ekranı (ADR 0103): iki sahte ekran, gerçek pencere yok."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from test_computer_tool import env
from test_computer_uia import DONE, YES, Env, FakeBackend, act

from artemis.brain.models import ToolCall
from artemis.computer.windows import UiElement
from artemis.computer.windows import WindowInfo as Seen
from artemis.computer.work_window import (
    NoWindow,
    Target,
    bring,
    choose_target,
    other_window,
    read_place,
    right_window,
    screen_keeper,
    window_names,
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


class Owned(Desktop):
    """Sahipli pencere üstte görünür ama `list_windows` onu saymaz, `control_window` reddeder."""

    def __init__(self, owned: Seen, *windows: Seen, focused: Seen) -> None:
        super().__init__(owned, *windows)
        self.owned, self.focused = owned, focused
        self.refuse = {(owned.hwnd, "focus")}

    def list_windows(self) -> SystemOutcome:
        listed = tuple(w for w in super().list_windows().windows if w.id != self.owned.hwnd)
        return SystemOutcome("ok", "", windows=listed)

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        return self.focused.hwnd, self.focused.rect


async def test_an_owned_popup_is_not_brought_to_the_front() -> None:
    # 2026-12-26: "en üstteki repoya gir" üç kez "Pencereyi öne getiremedim" dedi.
    page = Seen(2, "GitHub - Brave", "C:\\brave.exe", -8, ON[2])
    popup = Seen(20, "UmutErayAltay/artemis", "C:\\brave.exe", -8, ON[2])
    desktop = Owned(popup, page, CLAUDE, focused=page)
    found = await pick("en üstteki repoya gir", 2, desktop)
    assert found.window is not None and found.window.id == 2
    assert await bring(found, desktop) is None  # type: ignore[arg-type]
    # Odaktaki sahipli pencere iletişim kutusudur: iş onda sürer, öne alma denenmez.
    desktop = Owned(popup, page, focused=popup)
    found = await pick("Evet'e tıkla", 2, desktop)
    assert found.window is not None and found.window.id == 20
    assert await bring(found, desktop) is None and desktop.calls == []  # type: ignore[arg-type]


async def test_an_unreadable_window_list_is_not_an_empty_screen() -> None:
    desktop = Desktop(CLAUDE, BRAVE)
    desktop.list_windows = lambda: SystemOutcome("error", "zaman aşımı")  # type: ignore[method-assign]
    for goal, screen in (("Paint'te kare çiz", 2), ("Cloud'u küçült", 0), ("Cloud'u öne getir", 0)):
        with pytest.raises(NoWindow, match="okuyamadım"):
            await pick(goal, screen, desktop)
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
        ("Cloud'u, ikinci ekranı al ve küçült.", 2, "Cloud'u, küçült", "Cloud'u"),
        ("Cloud'u 2. ekran al ve öne getir", 2, "", "Cloud'u"),
        ("Artemis, Brave'i öne getir, yukarı kaydır", -1, "yukarı kaydır", "Brave'i"),
        ("Brave'i öne getir, yukarı kaydır ve 2. ekrana al", 2, "Brave'i öne getir, yukarı kaydır",
         "Brave'i öne getir, yukarı kaydır"),
        ("Brave'i aç ve öne getir", None, "", None),  # pencere daha yok, sırayı model yürütür
        ("Discord'u kapat ve Brave'i öne getir", None, "", None),
        ("Cloud'u, öne getir misin", -1, "", "Cloud'u"),  # araya virgül girmiş, hece düşmüş
        ("Diğer ekrandaki Brave'i öne getir", -1, "", "Diğer ekrandaki Brave'i"),
        ("videoyu 10 saniye öne al", None, "", None),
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


TERMINAL = Seen(12, "✳ Claude Code", "C:\\WindowsTerminal.exe", -18, ON[2])
CALC = Seen(7, "Hesap Makinesi", "C:\\ApplicationFrameHost.exe", -14, ON[2])
SETUP = Seen(8, "Ayarlar", "C:\\ApplicationFrameHost.exe", -14, ON[2])
SPOTIFY = Seen(5, "Spotify Premium", "C:\\Spotify.exe", -15, ON[1])


@pytest.mark.parametrize(
    ("goal", "window"),
    [
        # 2026-12-25 gecesi: "Claude" yazıya hiç doğru dökülmedi, öndeki pencere işlem gördü.
        ("Cloud'u, ikinci ekranı al ve küçült.", 3),
        ("Cloud uygulamasını ikinci ekrana al.", 3),
        ("Laude uygulamasını ikinci ekranı al.", 3),
        ("Cloud'e uygulamasını 2. ekran al", 3),
        ("Clawde uygulamasında ikinci ekranı alır mısın?", 3),
        ("Cloud'u öne getirir misin?", 3),
        ("Peki bana Cloud'u hemen öne getir", 3),
        ("Cloud'u açıp 2. ekrana al", 3),
        ("klodu küçült", 3),
        ("sesi kapat ve Cloud'u küçült", 3),
        ("hesap makinasını 1. ekrana al", 7),  # Ayarlar ile aynı süreç
        ("ayarları öne getir", 8),
        ("One Piece'i 2. ekrana al", 2),  # sekmenin başlığı
        ("Spotifayı öne getir", 5),  # simge durumunda
        ("Netflix'i 2. ekrana al", 2),  # pencere değil, tarayıcıdaki sayfa
    ],
)
async def test_a_misheard_name_still_finds_its_window(goal: str, window: int) -> None:
    desktop = Desktop(DISCORD, BRAVE, TERMINAL, CLAUDE, CALC, SETUP, minimized=(SPOTIFY,))
    found = await pick(goal, 0, desktop)
    assert found.window is not None and found.window.id == window


async def test_an_unknown_name_never_falls_back_to_another_window() -> None:
    unknown = Seen(6, "Yönetici aracı", "", -16, ON[2])  # süreç adı okunamadı
    for goal in ("Krom'u öne getir", "Krom uygulamasını 2. ekrana al", "Krom'u küçült"):
        with pytest.raises(NoWindow, match="“Krom”"):
            await pick(goal, 0, Desktop(BRAVE, CLAUDE, unknown))
    # Adın bir sözcüğü yetmez: "istemini" Steam'e, "Studio" VS Code'a benziyor.
    code = Seen(10, "a.py - Visual Studio Code", "C:\\Code.exe", -11, ON[2])
    steam = Seen(9, "Steam", "C:\\steamwebhelper.exe", -11, ON[2])
    for goal in ("Komut istemini öne getir", "Android Studio'yu 2. ekrana al", "Teams'i küçült"):
        with pytest.raises(NoWindow, match="adında açık bir pencere"):
            await pick(goal, 0, Desktop(BRAVE, code, steam))
    for goal in ("uygulamasını öne getir.", "diğer pencereyi 2. ekrana al"):  # ad yok
        with pytest.raises(NoWindow, match="Hangi pencere"):
            await pick(goal, 0, Desktop(BRAVE, CLAUDE))
    for goal in ("Artemis uygulamasını öne getirir misin?", "Artemis'i küçült"):
        with pytest.raises(NoWindow, match="kendi pencereme"):
            await pick(goal, 0, Desktop(BRAVE, CLAUDE, OWN))
    # Sıradan sözcük uygulama adına ya da sekme başlığına benzetilmez, öndeki pencere kalır.
    song = Seen(11, "Yeni Yağmur Sesi - YouTube - Brave", "C:\\brave.exe", -11, ON[2])
    for goal in ("siteyi kapat", "nerede kaldı", "açık olan pencereyi büyüt", "Sesi kapat",
                 "Yeni pencere aç", "formu kapat", "Yazı boyutunu 12'ye küçült", "interneti kapat"):
        found = await pick(goal, 0, Desktop(DISCORD, CLAUDE, steam, song, SETUP))
        assert found.window is None, goal


async def test_the_page_inside_the_window_is_left_to_the_model() -> None:
    for goal, rest in (
        ("Discord'daki sohbeti öne getir", "Discord'daki sohbeti aç"),
        ("Netflix'i 2. ekrana al", "Netflix'i aç"),  # öndeki sekme Netflix değil
        ("interneti öne getir", ""),
    ):
        assert (await pick(goal, 0, Desktop(CLAUDE, BRAVE, DISCORD))).goal == rest, goal


@pytest.mark.parametrize(
    ("text", "chosen", "right"),
    [
        ("Cloud uygulamasını ikinci ekrana alır mısın?", 1, 3),  # model Artemis'i seçmişti
        ("Cloud'u öne getirir misin?", 2, 3),  # model Brave'i seçmişti
        ("Cloud'u öne getirir misin?", 3, None),
        ("Cloud'u küçült ve Brave'i tam ekran yap", 3, None),  # ikisi de söylendi
        ("müzik çaları küçült ve Brave'i öne getir", 4, None),  # tarifi model bilebilir
        ("animeyi öne getir", 1, 2),
        ("Artemis'i küçült ve Brave'i öne getir", 1, None),
        ("pencereyi küçült, sesi kapat", 1, None),
        ("açık pencereleri düzenle", 4, None),
        ("Krom'u küçült", 2, "“Krom”"),
        ("Krom uygulamasını öne getir", 1, "“Krom”"),
        ("Krom'u öne getir", 6, "“Krom”"),
        ("Krom uygulamasını kapat", 2, "“Krom”"),
        ("gereksiz uygulamaları kapat", 2, None),  # tarif, ad değil
        ("One Piece'i öne getir", 2, None),
        ("Netflix'i öne getir", 2, None),
        ("Cloud'u öne getir", 12, 3),  # başlığı "Claude Code" olan terminal
        ("filmi tam ekran yap", 13, None),  # videosu olan uygulama, tarayıcı değil
        ("hesap makinesini ve Discord'u küçült", 7, None),
        ("diğer pencereyi öne getir", 4, None),  # listeyi gören model bilebilir
        ("Brave hariç bütün pencereleri küçült", 3, None),
        ("Brave'i küçült, not defterini sola yasla", 9, None),  # ikinci ad kalıba girmiyor
        ("hesap makinesini öne getir", 8, 7),  # Ayarlar aynı süreçte
        ("Cloud'u küçült ve Brave'i öne getir", 1, "Hangi pencere"),  # seçilen, ikisi de değil
        ("Cloud'u küçült ve Brave'i öne getir", 4, "Hangi pencere"),
        ("müzik çaları küçült ve Brave'i öne getir", 1, "Hangi pencere"),
    ],
)
def test_the_models_pick_is_checked_against_the_spoken_name(
    text: str, chosen: int, right: Any
) -> None:
    unknown = Seen(6, "Yönetici aracı", "", -16, ON[2])
    notes = Seen(9, "Adsız - Not Defteri", "C:\\Notepad.exe", -17, ON[2])
    media = Seen(13, "3.mkv - Medya Oynatıcı", "C:\\Microsoft.Media.Player.exe", -19, ON[2])
    desktop = Desktop(OWN, BRAVE, CLAUDE, DISCORD, CALC, SETUP, unknown, notes, TERMINAL, media)
    windows = desktop.list_windows().windows
    if isinstance(right, str):
        with pytest.raises(NoWindow, match=right):
            right_window(text, windows, chosen)
    else:
        found = right_window(text, windows, chosen)
        assert (found and found.id) == right
    assert window_names("2. ekrana al ve " * 2000) == []  # yapıştırılmış metin taranmaz


async def run(tmp_path: Path, goal: str, desktop: Desktop, **services: Any) -> tuple[Any, Any]:
    gate, context, host, backend, vision = env(tmp_path, mode="auto")
    for name in ("monitors", "visible_windows", "foreground_window", "foreground_process"):
        setattr(backend, name, getattr(desktop, name))
    context.services.update(system_control=desktop, **services)
    context.user_text = goal
    call = ToolCall(id="c", name="computer_use", arguments={"goal": goal})
    result = await gate.dispatch(call, context, TurnState(), lambda *_: True)
    # İş kalmadıysa oturum açılmaz: bitişi Artemis'in penceresini öne getirirdi.
    assert host.sessions == int(bool(vision.seen)) or not result.success
    return result, vision.seen


async def test_the_tool_moves_works_or_refuses(tmp_path: Path) -> None:
    desktop = Desktop(BRAVE, CLAUDE)
    _, seen = await run(tmp_path, "Diğer ekrandaki yazıya tıkla", desktop)
    assert desktop.calls[0] == (3, "focus", None)
    assert "öndeki penceredeki yazıya tıkla" in str(seen[0])  # öne alınınca "diğer" ters döner

    desktop = Desktop(CLAUDE, BRAVE)
    result, seen = await run(tmp_path, "Brave'i 2. ekrana al", desktop)
    assert result.success and seen == []
    assert desktop.calls == [(2, "move_to_screen", 2), (2, "focus", None)]

    desktop = Desktop(BRAVE, CLAUDE)
    result, seen = await run(tmp_path, "Cloud'u öne getirir misin?", desktop)
    assert result.success and seen == [] and "Öne getirdim" in result.message
    assert desktop.calls == [(3, "focus", None)]

    desktop = Desktop(CLAUDE, BRAVE)
    desktop.refuse = {(2, "move_to_screen")}
    result, seen = await run(tmp_path, "Brave'i 2. ekrana al ve animeyi başlat", desktop)
    assert not result.success and "2. ekrana alamadım" in result.message and seen == []

    desktop = Desktop(BRAVE, CLAUDE)
    result, seen = await run(tmp_path, "3. ekranda sekmeyi kapat", desktop)
    assert not result.success and "O ekranda" in result.message
    assert seen == [] and desktop.calls == []  # öndeki pencereye dokunulmadı


async def test_the_screen_a_window_was_moved_to_stays_the_work_screen(tmp_path: Path) -> None:
    # 2026-12-26: "Brave'i ikinci ekrana al" sonrası "videoyu başlat" onu 1. ekrana geri çekti.
    for goal in ("Brave'i ikinci ekrana alır mısın?", "Move Brave to the second screen"):
        chosen = [1]
        desktop = Desktop(BRAVE, CLAUDE)
        result, _ = await run(tmp_path, goal, desktop, computer_screen=chosen)
        assert result.success and chosen == [2], goal
        desktop.calls.clear()
        await run(tmp_path, "animeyi başlat", desktop, computer_screen=chosen)
        assert desktop.calls == [(2, "focus", None)]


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


@pytest.mark.parametrize(
    ("text", "does", "other"),
    [
        ("Discord'u kapat", "close", True),
        ("Krom uygulamasını kapat", "close", True),
        ("Cloud'u küçült", "shrink", True),
        ("Cloud'u kapat ve Brave'i tam ekran yap", "close", True),  # kapandı, Brave altındaydı
        ("Brave'i kapat", "close", False),
        ("One Piece'i kapat", "close", False),
        ("YouTube'u kapat", "close", False),
        ("Discord'u ve Brave'i kapat", "close", False),
        ("Brave ve Discord'u kapat", "close", False),
        ("Cloud'u küçült, sonra bu sekmeyi kapat", "close", False),
        ("diğer pencereyi kapat", "close", False),
        ("Discord hariç hepsini kapat", "close", False),
        ("küçült", "shrink", False),
    ],
)
def test_close_and_shrink_belong_to_the_named_window(text: str, does: str, other: bool) -> None:
    assert other_window(text, does, BRAVE.title, BRAVE.exe) is other


async def test_the_window_in_front_is_not_closed_for_an_absent_one() -> None:
    button = UiElement(1, "Button", "Kapat", (280, 0, 30, 20), True, False)
    for step in (act(type="click_element", element=1), act(type="key", keys="alt+f4")):
        for goal, sent in (("Discord'u kapat", 0), ("App'i kapat", 1), ("pencereyi kapat", 1)):
            session = Env(step, DONE, YES, backend=FakeBackend([button]))  # öndeki app.exe
            await session.run(goal)
            assert len(session.backend.calls) == sent, (step, goal)


WORD = Seen(20, "Belge1 - Word", "C:\\WINWORD.exe", -20, ON[1])
FILES = Seen(21, "İndirilenler - Dosya Gezgini", "C:\\explorer.exe", -21, ON[1])
STEAM = Seen(22, "Steam", "C:\\steamwebhelper.exe", -22, ON[1])
MAIL = Seen(26, "Gmail - Brave", "C:\\brave.exe", -8, ON[2])


@pytest.mark.parametrize(("goal", "rest", "window"), [
    ("Discord'u öne getir lütfen", "", 4),
    ("Hayır, Cloud'u öne getir", "", 3),
    ("Öne getir Discord'u", "", 4),
    ("Cloud'u öne getir ve yukarı kaydır", "yukarı kaydır", 3),
    # Önce söylenen iş düşmez, cümle modele eksiksiz gider.
    ("Videoyu durdurup Discord'u öne getir", "Videoyu durdurup Discord'u öne getir", 4),
    ("Discord'u kapatıp Brave'i öne getir", "Discord'u kapatıp Brave'i öne getir", None),
])
async def test_no_part_of_the_sentence_is_lost(goal: str, rest: str, window: int | None) -> None:
    desktop = Desktop(BRAVE, CLAUDE, DISCORD)
    target = await choose_target(goal, 0, desktop, desktop)
    assert (target.goal, target.window and target.window.id) == (rest, window)


@pytest.mark.parametrize("goal", ["Dosyayı kapat", "sistemi kapat", "ekran kilidini kapat"])
async def test_an_ordinary_noun_is_not_an_application(goal: str) -> None:
    desktop = Desktop(WORD, FILES, STEAM, CLAUDE)
    assert (await choose_target(goal, 0, desktop, desktop)).window is None


async def test_the_spoken_screen_picks_between_two_windows_of_one_app() -> None:
    desktop = Desktop(BRAVE, MAIL, CLAUDE)
    target = await choose_target("2. ekrandaki Brave'i öne getir", 0, desktop, desktop)
    assert target.window and target.window.id == MAIL.hwnd


def test_a_second_unnamed_target_and_an_absent_browser() -> None:
    windows = Desktop(BRAVE, CLAUDE).list_windows().windows
    assert right_window("Discord'u kapat ve bunu tam ekran yap", windows, 2) is None
    with pytest.raises(NoWindow):
        right_window("Google Chrome'u küçült", windows, 2)
    said = "Discord'u kapat, sonra bu sekmeyi kapat"
    assert not other_window(said, "close", BRAVE.title, BRAVE.exe)
