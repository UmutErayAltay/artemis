"""Bilgisayar kullanımı hangi pencerede, hangi ekranda çalışacak (ADR 0103).

Model tek pencerenin öğelerini görür: iki ekranın listesi (Brave + Claude ~16.500 karakter) yerel
modelin bağlamına (~6.600) sığmaz. Bu yüzden ekranı kullanıcı, pencereyi kod seçer; adı geçen
uygulama başka ekrandaysa oraya çekilir.
"""

from __future__ import annotations

import os
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from artemis.computer.planner import monitor_index_for_rect
from artemis.i18n import t
from artemis.tools.base import run_blocking
from artemis.tools.system_control import SystemControl, WindowInfo

Rect = tuple[int, int, int, int]
_FOLD = str.maketrans("ıöüşçğâîû", "iouscgaiu")

_BROWSERS = frozenset({"brave", "chrome", "msedge", "firefox", "opera", "vivaldi"})
_BROWSER_WORDS = re.compile(r"(?<!\w)(?:tarayıcı|you?tub?e|browser)", re.IGNORECASE)
_TAB_WORDS = re.compile(r"(?<!\w)(?:sekme|tab(?!\w))", re.IGNORECASE)
_VIDEO_WORDS = re.compile(r"(?<!\w)(?:anime|dizi(?!l)|film|bölüm|video)", re.IGNORECASE)
_OTHER_TABBED = re.compile(
    r"(?<!\w)(?:defter|gezgin|terminal|explorer|notepad|kod|code|excel|editör)", re.IGNORECASE
)
# "Bu sekmeyi kapat" öndeki uygulamayı da anlatabilir: başka pencereye taşınmaz.
_CLOSES_THIS = re.compile(
    r"(?:(?<!\w)(?:bu|şu)\s+sekme\w*|^\W*sekmeyi)\s+(?:kapat|sil)", re.IGNORECASE
)
_KEEPS_TABS = frozenset(  # kendi sekmesi ya da videosu olan uygulamalar
    {"code", "cursor", "notepad", "notepad++", "sublime_text", "explorer", "windowsterminal",
     "excel", "winword", "powerpnt", "acrobat", "acrord32", "obsidian", "devenv", "pycharm64",
     "idea64", "vlc", "mpv", "mpc-hc64", "potplayermini64", "whatsapp", "telegram",
     "applicationframehost"}
)


def fold(text: str) -> str:
    """Küçük harf, Türkçe harfsiz ve aynı uzunlukta: eşleşme yeri özgün metinde de geçerlidir."""
    return text.replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)


def _folded(pattern: str) -> re.Pattern[str]:
    """`fold` edilmiş metinde aranan desen; `\\W` ile `\\w` ayrı kalsın diye küçültülmez."""
    return re.compile(pattern.translate(_FOLD))


_NTH = (
    r"(?:(?P<other>diğer|öbür|öteki|other)|(?P<right>sağ(?:daki)?|right)|"
    r"(?P<left>sol(?:daki)?|left)|"
    r"(?:(?P<n1>1|ilk|birinci|first)|(?P<n2>2|ikinci|second)|(?P<n3>3|üçüncü|third))"
    r"(?:\.|\s+numaralı)?)"
)
_END = (  # "taşı", "alsana", "çeker misin", "taşıyıp"
    r"(?:y?[ıiuü]n(?:[ıiuü]z)?|sana|sene|y?[ıiuü]ver(?:sene)?|y?[ıiuü]p|"
    r"(?:[aeıiuü]?r|y?[ae]bilir)\s+m[ıiuü]s[ıiuü]n(?:[ıiuü]z)?)?(?!\w)"
)
_PLACE = _folded(
    rf"(?<!\w){_NTH}\s*(?:(?:ekran|monitör)(?:[dt][ae](?P<suffix>\w*)|[ae]\s+(?P<move>"
    rf"(?:(?P<look>geç|bak|dön)|(?:taşı|al|at|sürükle|çek|getir|koy|aktar|yolla)){_END}))|"
    r"(?:screen|monitor)(?!\w))"
)
_BREAK = _folded(r"[,;]|(?<!\w)(?:ve|sonra|ardından)(?!\w)")
_LOOSE = " \t.,;:!?…"
_TAIL = re.compile(r"(?:[\s,;]|(?<!\w)(?:ve|sonra|ardından)(?!\w))+$", re.IGNORECASE)
_LEAD = re.compile(r"^(?:(?:ve|sonra|ardından|orada|de|da)(?!\w)[\s,]*)+", re.IGNORECASE)
_PET = re.compile(r"pet[\s’']?(?:i|in|ini|imi)?")
_THIS = frozenset(
    {"bunu", "sunu", "onu", "bu", "su", "pencereyi", "pencere", "uygulamayi", "uygulama", "ondeki",
     "ekrani", "acik", "olan", "de", "da", "bir", "lutfen", "hadi", "simdi", "tamam", "artemis"}
)
# Menü ve arama kutusu hangi ekranda açılırsa açılsın işin parçasıdır.
_SHELL = frozenset({"searchhost", "startmenuexperiencehost", "shellexperiencehost"})


class NoWindow(Exception):
    """İstenen pencere ya da ekran yok; öndeki pencerede sürdürmek yanlış yerde tıklamaktır."""


def _stem(exe: str) -> str:
    return exe.replace("\\", "/").rsplit("/", 1)[-1].casefold().removesuffix(".exe")


def is_placement(text: str) -> bool:
    """"X'i 2. ekrana al" gibi pencere taşıma komutu mu."""
    said = _find_place(fold(text))
    return said is not None and said["move"] is not None


def _find_place(folded: str) -> re.Match[str] | None:
    """Taşıma önce gelir: "1. ekrandaki Brave'i 2. ekrana al"da hedef 2. ekrandır."""
    found = list(_PLACE.finditer(folded))
    return next((m for m in found if m["move"]), found[0] if found else None)


def _app(window: WindowInfo) -> str:
    return re.split(r"[.\s]", window.process.casefold(), maxsplit=1)[0]


def _overlap(goal: str, window: WindowInfo) -> int:
    words = set(re.findall(r"\w+", goal.casefold()))
    return len(words & set(re.findall(r"\w{3,}", window.title.casefold())))


def meant_windows(
    goal: str, windows: Sequence[WindowInfo], front: WindowInfo | None, *, loose: bool
) -> list[WindowInfo]:
    """Cümlenin anlattığı uygulamanın açık pencereleri; adı geçmiyor ya da belirsizse boş.

    `front`: iş söylenmeden kalırsa üzerinde çalışılacak pencere. `loose`: ekran seçiliyken
    "One Piece sekmesi", "animeyi başlat" önde sekmesiz uygulama varsa tarayıcıyı anlatır; seçim
    yokken yalnız Artemis öndeyse öyledir, yoksa kullanıcının baktığı pencere bırakılırdı."""
    words = set(re.findall(r"\w+", goal.casefold()))

    def said(name: str) -> bool:  # ekli yazım da sayılır: "painti", "whatsappta"
        return len(name) > 3 and any(word.startswith(name) for word in words)

    named = {_app(w) for w in windows if said(_app(w))}
    if not named:  # süreç adı mspaint/ApplicationFrameHost olabilir: "Adsız - Paint" sonu
        windows = [w for w in windows if said(w.title.casefold().rsplit(" - ", 1)[-1])] or windows
        named = {_app(w) for w in windows if said(w.title.casefold().rsplit(" - ", 1)[-1])}
    if not named:
        elsewhere = front is not None and (
            _app(front) not in _KEEPS_TABS and not _CLOSES_THIS.search(goal)
            if loose else front.title.casefold().startswith("artemis")
        )
        tabs = not _OTHER_TABBED.search(goal) and (
            _TAB_WORDS.search(goal) or (loose and _VIDEO_WORDS.search(goal))
        )
        if (elsewhere and tabs) or _BROWSER_WORDS.search(goal):
            named = {_app(w) for w in windows} & _BROWSERS
    return [w for w in windows if _app(w) in named] if len(named) == 1 else []


def pick_window(goal: str, windows: Sequence[WindowInfo]) -> WindowInfo | None:
    """Hedefte adı geçen uygulamanın açık penceresi; öndeyse, yoksa ya da belirsizse None.

    Küçük model `window_list` + `window_control` zincirini kurmadan `computer_use` çağırıyor;
    oturum da öndeki yanlış pencerede çalışıyordu (`gercek_hayat`, 2026-12-23)."""
    front = next((w for w in windows if w.active), None)
    found = meant_windows(goal, windows, front, loose=False)
    if not found or any(w.active for w in found):
        return None
    return max(found, key=lambda w: _overlap(goal, w))


@dataclass(frozen=True)
class Place:
    """Cümlede söylenen ekran."""

    index: int  # 1 tabanlı; 0: böyle bir ekran yok ya da hangisi olduğu belirsiz
    rest: str  # modele kalan iş; boşsa yalnız pencere yerleştirilir
    moved: str | None = None  # "Brave'i 2. ekrana al" içindeki "Brave'i"


def read_place(goal: str, monitors: Sequence[Rect], current: int) -> Place | None:
    """"Diğer ekranda ...", "X'i 2. ekrana al"; ekran söylenmediyse None. `current`: şimdiki."""
    folded = fold(goal)
    said = _find_place(folded)
    if said is None:
        return None
    if said["other"]:
        index = 3 - current if len(monitors) == 2 else 0
    elif said["right"] or said["left"]:
        edge = (max if said["right"] else min)(monitors, key=lambda m: m[0])
        index = list(monitors).index(edge) + 1
    else:
        index = next(n for n in (1, 2, 3) if said[f"n{n}"])
    index = index if index <= len(monitors) else 0
    if said["move"] is None:
        # Pencere öne alınınca "diğer ekran" öbür taraf olur; model geri dönmesin.
        front = "front window"
        if said["suffix"] is not None:
            front = "öndeki pencerede" + goal[slice(*said.span("suffix"))]
        return Place(index, goal[: said.start()] + front + goal[said.end() :])
    start = max((m.end() for m in _BREAK.finditer(folded, 0, said.start())), default=0)
    before = _TAIL.sub("", goal[:start]).strip(_LOOSE)
    after = _LEAD.sub("", goal[said.end() :].strip(_LOOSE)).strip(_LOOSE)
    rest = ", ".join(part for part in (before, after) if part)
    # "Brave'i aç ve 2. ekrana al": taşınan, önceki cümlecikte anılandır.
    moved = goal[start : said.start()].strip() or before
    return Place(index, rest, None if said["look"] else moved)


@dataclass
class Target:
    """Oturumun hedefi: kalan iş, pencere ve (seçildiyse) ekran."""

    goal: str
    screen: int = 0
    window: WindowInfo | None = None
    move: bool = False
    pet: int = 0  # petin taşınacağı ekran
    known: frozenset[int] = frozenset()


def front_screen(windows: Sequence[Any], monitors: Sequence[Rect]) -> int:
    """Artemis dışındaki en üst pencerenin ekranı; pencere yoksa ana ekran."""
    rects = (w.rect for w in windows if w.pid != os.getpid())
    return next((monitor_index_for_rect(rect, list(monitors)) for rect in rects), 1)


async def choose_target(
    goal: str, screen: int, backend: Any, control: SystemControl | None
) -> Target:
    """Pencereyi ve ekranı seçer; oturum Artemis'i gizlemeden önce çağrılır (ön plan değişir).

    `screen`: ayardaki ekran (0: öndeki pencere). Bulunamazsa `NoWindow`."""
    if control is None:
        return Target(goal)  # sahte ekranlı ölçüm gerçek pencere görmez
    lost = t(
        "O ekranda çalışabileceğim açık bir pencere bulamadım. Pencereyi aç ya da adını söyle."
    )
    unread = t("Açık pencereleri okuyamadım; yeniden söyle.")
    asked = bool(screen or _PLACE.search(fold(goal)))
    try:
        outcome = await run_blocking(control.list_windows)
        if asked and outcome.status != "ok":  # "pencere yok" sanıp yanlış pencere seçilmesin
            raise NoWindow(unread)
        listed = list(outcome.windows)
        if not asked:
            return Target(goal, window=pick_window(goal, listed))
        monitors = list(await run_blocking(backend.monitors))
        seen = [w for w in await run_blocking(backend.visible_windows) if w.pid != os.getpid()]
    except (AttributeError, OSError, RuntimeError, ValueError):
        if asked:
            raise NoWindow(unread) from None
        return Target(goal)
    where = {w.hwnd: monitor_index_for_rect(w.rect, monitors) for w in seen}  # üstteki önce
    if len(monitors) < 2 or screen > len(monitors):
        screen = 0  # seçilen ekran takılı değil
    current = screen or front_screen(seen, monitors)
    place = read_place(goal, monitors, current) if len(monitors) > 1 else None
    if place is None and not screen:
        return Target(goal, window=pick_window(goal, listed))
    index = screen if place is None else place.index
    target = Target(
        goal if place is None else place.rest, index,
        known=frozenset(where) | {w.id for w in listed},
    )
    if not index:
        raise NoWindow(lost)
    moved = None if place is None else place.moved
    names = [w for w in re.findall(r"[\w’']+", fold(moved or "")) if w not in _THIS]
    if _PET.fullmatch(" ".join(names)):
        # Petin gideceği ekran, kalan işin ekranı değildir.
        target = Target("")
        if place is not None and place.rest:
            target = await choose_target(place.rest, screen, backend, control)
        target.pet = index
        return target
    if moved is not None and _TAB_WORDS.search(moved):  # taşınan pencere, istenen sekme
        target.goal = ", ".join(part for part in (f"{moved} aç", target.goal) if part)
    listed = [w for w in listed if _app(w) != "artemis"]
    ids = [n for n in where if moved is not None or where[n] == index]
    top = next((w for w in seen if ids and w.hwnd == ids[0]), None)
    front = None if top is None else WindowInfo(top.hwnd, top.title, _stem(top.exe), False)
    found = meant_windows(goal if moved is None else moved, listed, front, loose=True)
    if found:
        # Seçilen ekrandaki pencere önce gelir; başka ekrandaki ancak o yoksa çekilir.
        text = goal
        target.window = max(found, key=lambda w: (where.get(w.id) == index, _overlap(text, w)))
        target.move = where.get(target.window.id) != index
        return target
    if names:
        raise NoWindow(t("“{name}” adında açık bir pencere bulamadım.").format(name=moved))
    if front is None:
        raise NoWindow(lost)
    target.window = front
    target.move = where[front.id] != index
    return target


async def bring(target: Target, control: SystemControl) -> str | None:
    """Pencereyi gerekirse seçilen ekrana çeker, sonra öne alır; olmadıysa nedeni."""
    window = target.window
    if window is None:
        return None
    try:
        if target.move:
            moved = await run_blocking(
                control.control_window, window.id, "move_to_screen", screen=target.screen
            )
            if moved.status != "ok":
                return t("Pencereyi {n}. ekrana alamadım.").format(n=target.screen)
        outcome = await run_blocking(control.control_window, window.id, "focus")
    except (AttributeError, OSError, RuntimeError, ValueError):
        return t("Pencereyi öne getiremedim.")
    return None if outcome.status == "ok" else t("Pencereyi öne getiremedim.")


def screen_keeper(
    target: Target, backend: Any, control: SystemControl
) -> Callable[[], Awaitable[str | None]] | None:
    """Her adımdan önce öndeki pencerenin seçilen ekranda olduğunu sağlayan denetim.

    İş sırasında açılan pencere ekrana çekilir; kullanıcının öbür ekranda tıkladığı pencereye
    girdi gitmez, çalışılan pencere yeniden öne alınır. Olmazsa durma nedenini döndürür."""
    if not target.screen or target.window is None:
        return None
    known, current = set(target.known), target.window

    async def front() -> tuple[int, str, int, int]:
        hwnd, rect = await run_blocking(backend.foreground_window)
        exe, pid = await run_blocking(backend.foreground_process)
        monitors = await run_blocking(backend.monitors)
        return hwnd, _stem(exe), pid, monitor_index_for_rect(rect, list(monitors))

    async def back(front_id: int) -> bool:
        """Çalışılan pencereyi öne alır; iş onu kapattıysa ekrandaki sıradakini."""
        nonlocal current
        # Öndeki yanlış ekrandaki pencere çalışılanın kendisiyse taşınmıştır: geri çekilir.
        own = Target("", target.screen, current, move=current.id == front_id)
        if await bring(own, control) is None:
            return True
        monitors = list(await run_blocking(backend.monitors))
        seen = [w for w in await run_blocking(backend.visible_windows) if w.pid != os.getpid()]
        if any(w.hwnd == current.id for w in seen):
            return False
        for w in seen:
            if monitor_index_for_rect(w.rect, monitors) == target.screen:
                current = WindowInfo(w.hwnd, w.title, _stem(w.exe), False)
                return await bring(Target("", target.screen, current), control) is None
        return False

    async def keep() -> str | None:
        nonlocal current
        try:
            for _ in range(3):  # her düzeltmeden sonra öndeki pencereye yeniden bakılır
                hwnd, name, pid, index = await front()
                if pid == os.getpid() or name in _SHELL:
                    return None
                if index == target.screen:
                    known.add(hwnd)
                    current = WindowInfo(id=hwnd, title="", process=name, active=True)
                    return None
                if hwnd not in known:
                    known.add(hwnd)
                    opened = WindowInfo(id=hwnd, title="", process=name, active=True)
                    if await bring(Target("", target.screen, opened, move=True), control) is None:
                        continue
                if not await back(hwnd):
                    break
        except (AttributeError, OSError, RuntimeError, ValueError):
            return None  # okunamayan ön planı adım denetimi (`_stale_reason`) zaten reddeder
        return t("Öndeki pencere seçtiğin ekranda değil; yanlış yere tıklamamak için durdum.")

    return keep
