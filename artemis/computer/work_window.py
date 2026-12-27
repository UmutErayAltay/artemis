"""Bilgisayar kullanımı hangi pencerede, hangi ekranda çalışacak (ADR 0103).

Model tek pencerenin öğelerini görür: iki ekranın listesi (Brave + Claude ~16.500 karakter) yerel
modelin bağlamına (~6.600) sığmaz. Bu yüzden ekranı kullanıcı, pencereyi kod seçer; adı geçen
uygulama başka ekrandaysa oraya çekilir.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, replace
from typing import Any, NamedTuple

from artemis.computer.planner import monitor_index_for_rect
from artemis.i18n import t
from artemis.tools.app_resolver import closest
from artemis.tools.base import run_blocking
from artemis.tools.open_targets import SITES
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
     "applicationframehost", ""}  # "": Microsoft.Media.Player gibi (bkz. `_app`)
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
    r"(?:(?P<n1>1|ilk|birinci|first|1st)|(?P<n2>2|ikinci|second|2nd)|"
    r"(?P<n3>3|üçüncü|third|3rd))"
    r"(?:\.|\s+numaralı)?)"
)
_END = (  # "taşı", "alsana", "çeker misin", "getir misin" (hece düşmüş), "taşıyıp"
    r"(?:y?[ıiuü]n(?:[ıiuü]z)?|sana|sene|y?[ıiuü]ver(?:sene)?|y?[ıiuü]p|"
    r"(?:[aeıiuü]?r|y?[ae]bilir)?\s+m[ıiuü]s[ıiuü]n(?:[ıiuü]z)?)?(?!\w)"
)
# Ek yanlış yazıya dökülebilir: "ikinci ekranı al", "2. ekran aldım" da taşımadır (2026-12-25).
_PLACE = _folded(
    rf"(?<!\w){_NTH}\s*(?:(?:ekran|monitör)(?:[dt][ae](?P<suffix>\w*)|[aeıi]?\s+(?P<move>"
    rf"(?:(?P<look>geç|bak|dön)|(?:taşı|al(?:d[ıi]m)?|at|sürükle|çek|getir|koy|aktar|yolla)){_END}))|"
    r"(?:screen|monitor)(?!\w))"
)
# "10 saniye öne al" videoyu sarmaktır: yalnız pencereye özgü eylemler sayılır.
_FRONT = _folded(rf"(?<!\w)(?<!saniye\s)(?<!dakika\s)öne\s+(?:getir|çıkar){_END}")
_BREAK = _folded(r"[,;]|(?<!\w)(?:ve|sonra|ardından)(?!\w)")
_LOOSE = " \t.,;:!?…"
_TAIL = re.compile(r"(?:[\s,;]|(?<!\w)(?:ve|sonra|ardından)(?!\w))+$", re.IGNORECASE)
_LEAD = re.compile(r"^(?:(?:ve|sonra|ardından|orada|de|da)(?!\w)[\s,]*)+", re.IGNORECASE)
_PET = re.compile(r"pet[\s’']?(?:i|in|ini|imi)?")
_THIS = frozenset(
    {"bunu", "sunu", "onu", "bu", "su", "ondeki", "acik", "olan", "de", "da", "bir", "lutfen",
     "hadi", "simdi", "tamam", "peki", "bana", "geri", "tekrar", "yine", "yeniden", "hemen",
     "hayir", "evet", "yok", "olmadi", "o", "zaman", "artik", "acaba", "mi", "tesekkurler",
     "tesekkur", "ederim", "sag", "ol", "sagol"}
)
# Aynı cümlecikte önce söylenen iş: "videoyu durdurup Discord'u öne getir".
_WORK = _folded(
    r"(?<!\w)(?:\w+[ıiuü]p|(?:kapat|küçült|büyüt|aç|durdur|duraklat|başlat|oynat|kıs|kaydır|tıkla|"
    r"yaz|sil|kaydet))(?=\s)"
)
# Adı söylenmeyen ikinci hedef: "Discord'u kapat, sonra bu sekmeyi kapat".
_HERE = _folded(
    r"(?<!\w)(?:[bş]unu|(?:bu|şu|öndeki|açık\s+olan)\s+\w+|(?:pencere|sekme)yi)(?!\w)"
)
_NOUNS = frozenset({"sistem", "kilit", "kilid", "kilidi"})  # ünsüzleri Steam ve Claude ile aynı
# Ad değil, hangisi olduğudur: kod bulamaz, listeyi gören model bulabilir.
_WHICH = _folded(
    r"(?<!\w)(?:(?:diğer|öbür|öteki|önceki|sonraki|bütün|aktif)\w*|"
    r"(?:tüm|hepsi|başka)(?:[sn]?[ıiuü]n?[ıiuü]?)?|son|ilk|birinci|ikinci|üçüncü|her|iki|yeni|"
    r"\w{3,}[dt][ae]ki(?:n[ıi]|ler\w*)?)(?!\w)"
)
_EXCEPT = _folded(r"(?<!\w)(?:hariç|haricinde|dışında)")
# Pencere değil, tarayıcıdaki sayfa: "Netflix'i öne getir".
_PAGE = re.compile(rf"(?<!\w)(?:internet|(?P<site>{'|'.join(SITES)}))")
_WITHIN = re.compile(r"[’'][dt][ae]ki(?!\w)")  # "Discord'daki sohbeti"
_KIND = r"(?:uygulama|pencere|program)"
_KIND_WORD = re.compile(rf"{_KIND}|ekran|klasor|oyunu(?:nu)?$|oldugu$")
_KIND_OF = _folded(r"(?<!\w)(?:uygulamas|penceres|programın)")  # "X uygulaması": X addır
_KIND_ANY = re.compile(rf"(?<!\w){_KIND}")  # "boş pencereyi": önündeki tariftir
# Eylem yazılır: "öne" katlanınca "One Piece"in ilk sözcüğüyle aynıdır.
_NOT_NAME = _folded(rf"(?<!\w)(?:{_NTH}\s*(?:ekran|monitör)|öne\s+(?:getir|çıkar))\w*")
# Okunuşa yalnız adın söylendiği yerde bakılır: bütün cümlede "kaldı" Claude'a 0,9 benziyor.
_CALLED = _folded(
    rf"(?<!\w)((?:(?!(?:ve|sonra|ardından|\w+[ıiuü]p)\s|{_KIND})[\w’']+\s+){{1,3}})"
    rf"(?:(?P<kind>{_KIND}\w*)|küçült|büyüt|kapat|tam\s+ekran|simge\s+durum)"
)
_DOES = _folded(rf"(?:{_KIND}\w*\s+)?(?:(?P<shrink>küçült|simge\s+durum)|(?P<close>kapat))")
_OBJECT = re.compile(r"[’'][yn]?[iu](?!\w)")  # "Cloud'u", "Teams'i"; "Word'deki" değil
_SUFFIX = re.compile(r"(?:[iu]n|[ny]?[aeiu]|[dt][ae](?:n|ki)?)$")
# Menü ve arama kutusu hangi ekranda açılırsa açılsın işin parçasıdır.
_SHELL = frozenset({"searchhost", "startmenuexperiencehost", "shellexperiencehost"})


class NoWindow(Exception):
    """İstenen pencere ya da ekran yok; öndeki pencerede sürdürmek yanlış yerde tıklamaktır."""


class _Name(NamedTuple):
    """Pencere adı beklenen yerde söylenen."""

    text: str
    titled: bool  # pencere başlığında ve bilinen sitelerde de aranır; "sesi kapat" aranmaz
    sure: bool  # uyan pencere yoksa hiçbirine dokunulmaz; "müzik çaları küçült" tariftir


def _missing(name: _Name | None) -> NoWindow:
    if name is None or _WHICH.search(fold(name.text)) or _BROWSER_WORDS.search(name.text):
        return NoWindow(t("Hangi pencere? Adını söyle."))  # ad düşmüş ya da birden çok aday var
    if _own(name.text):
        return NoWindow(t("Bilgisayarı kullanırken kendi pencereme dokunamam."))
    return NoWindow(t("“{name}” adında açık bir pencere bulamadım.").format(name=name.text))


def _stem(exe: str) -> str:
    return exe.replace("\\", "/").rsplit("/", 1)[-1].casefold().removesuffix(".exe")


_EN_PLACE = re.compile(
    r"^\W*(?:(?:artemis|ok|okay|now|please|can you|could you)\W+)*"
    r"(?:move|put|send|bring|drag|pull)\s+(?:the\s+)?(?P<name>\w.{0,60}?)(?:\s+(?:window|app))?\s+(?:"
    r"(?:on|to|onto)\s+(?:the\s+)?(?:(?P<nth>first|second|third|1st|2nd|3rd|left|right|other)\s+"
    r"(?:screen|monitor)|(?:screen|monitor)\s+(?P<n>[123]|one|two|three))|(?P<front>to\s+(?:the\s+)?front))"
    r"(?:(?:\s*,|\s+and)(?:\s+then)?\s+(?P<rest>\w.*))?\W*$",
    re.IGNORECASE,
)
_EN_NUMBERS = {"one": "1", "two": "2", "three": "3"}


def in_turkish(goal: str) -> str:
    """"Move Brave to the second screen" → "Brave'i second ekrana al": tek kural kümesi yeter."""
    found = _EN_PLACE.match(goal)
    if found is None:
        return goal
    name = re.sub(r"['’]s$", "", found["name"])
    if name.lower() in ("it", "this", "this window", "that window", "the window"):
        name = "bunu"  # adı olmayan pencere: öndeki
    else:
        name += "'i"
    which = found["nth"] or _EN_NUMBERS.get((found["n"] or "").lower(), found["n"])
    said = f"{name} " + ("öne getir" if found["front"] else f"{which} ekrana al")
    return f"{said}, {found['rest']}" if found["rest"] else said


def is_placement(text: str) -> bool:
    """"X'i 2. ekrana al" gibi pencere taşıma komutu mu."""
    said = _find_place(fold(in_turkish(text)))
    return said is not None and said["move"] is not None


def _find_place(folded: str) -> re.Match[str] | None:
    """Taşıma önce gelir: "1. ekrandaki Brave'i 2. ekrana al"da hedef 2. ekrandır."""
    found = list(_PLACE.finditer(folded))
    return next((m for m in found if m["move"]), found[0] if found else None)


def _app(window: WindowInfo) -> str:
    app = re.split(r"[.\s]", window.process.casefold(), maxsplit=1)[0]
    return "" if app == "microsoft" else app  # Microsoft.Media.Player: ad değil, yayıncı


def _tail(window: WindowInfo) -> str:
    return window.title.casefold().rsplit(" - ", 1)[-1]


def _key(window: WindowInfo) -> str:
    """Hesap Makinesi ile Ayarlar aynı süreçte görünür, başlıkları ayırır."""
    app = _app(window)
    return _tail(window) if app in ("", "applicationframehost") else app


def _own(name: str) -> bool:
    return fold(name) == "artemis"


def _words(phrase: str) -> list[re.Match[str]]:
    """Ad olabilecek sözcükler: ekran sözü, "öne getir" ve "pencere" gibileri dışındakiler."""
    folded = _NOT_NAME.sub(lambda m: " " * len(m[0]), fold(phrase))
    words = [
        m for m in re.finditer(r"(?<![\w’'])\w+", folded)
        if m[0] not in _THIS and not _KIND_WORD.match(m[0])
    ]
    return [m for m in words if not _own(m[0])] or words  # "Artemis, Cloud'u ..."


def _name(phrase: str, *, moved: bool = False) -> _Name | None:
    """Öbekteki ad, eksiz: "Cloud uygulamasını", "sonra bana Cloud'u hemen" -> Cloud.

    `moved`: "X'i 2. ekrana al" ya da "X'i öne getir" içindeki öbek."""
    words = _words(phrase)
    ends = [
        i for i, m in enumerate(words, 1)
        if _OBJECT.match(m.string, m.end()) and not m[0][-1].isdigit()
    ]
    if ends:  # ekiyle yazılmış özel ad, önündeki büyük harflilerle: "Android Studio'yu"
        words = words[: ends[-1]]
        lower = [i for i, m in enumerate(words[:-1], 1) if not phrase[m.start()].isupper()]
        words = words[lower[-1] if lower else 0 :]
    if not words:
        return None
    text = " ".join(phrase[m.start() : m.end()] for m in words)
    proper, which = bool(ends), _WHICH.search(fold(text)) is not None
    named = _KIND_OF.search(fold(phrase)) or (moved and not _KIND_ANY.search(fold(phrase)))
    vague = which or _TAB_WORDS.search(text) or _VIDEO_WORDS.search(text)
    return _Name(
        text, (moved or proper) and not which, proper or (bool(named) and not vague)
    )


def _called(goal: str) -> list[tuple[_Name, str | None]]:
    """Ad beklenen yerlerde söylenenler ve istenen iş: "sesi kapat ve Cloud'u küçült"."""
    folded = fold(goal)
    called: list[tuple[_Name, str | None]] = []
    for m in _CALLED.finditer(folded):
        if name := _name(goal[m.start() : m.end("kind") if m["kind"] else m.end(1)]):
            does = _DOES.match(folded, m.end(1))
            called.append((name, does.lastgroup if does else None))
    return called


def _parts(process: str) -> str:
    """WindowsTerminal -> Windows Terminal: "terminali öne getir" adın bir sözcüğüdür."""
    return " ".join(re.findall(r"[A-Z]?[a-z\d]+|[A-Z]+", process))


def _sounds(
    spoken: Collection[str], windows: Sequence[WindowInfo], *, whole: bool = False
) -> list[WindowInfo]:
    """Yazıya yanlış dökülen adın ("Cloud", "Laude") okunuşça anlattığı pencereler.

    `whole`: pencere adının tek sözcüğü yetmez; "dosyayı kapat" Dosya Gezgini değildir."""
    forms = {form for s in map(fold, spoken) for form in (s, _SUFFIX.sub("", s)) if len(form) > 2}
    if whole and forms & _NOUNS:
        return []

    def named(names: Collection[str]) -> set[str]:
        return {name.replace(" ", "") for name in names} if whole else set(names)

    apps: dict[str, list[WindowInfo]] = {}
    for w in windows:
        apps.setdefault(_key(w), []).append(w)
    # Başlığa sonra bakılır: "Claude Code" yazan terminal Claude'a rakip olmasın.
    key = closest(forms, {
        key: named({key, _parts(found[0].process)})
        for key, found in apps.items() if key == _app(found[0])
    }) or closest(forms, {key: named(set(map(_tail, found))) for key, found in apps.items()})
    return apps[key] if key else []


def _mentions(words: Sequence[str], window: WindowInfo) -> bool:
    """Kalıba girmeyen ad: "Brave'i küçült, not defterini sola yasla"."""
    spans = {" ".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, i + 4)}
    return bool(_sounds(spans, [window]))


def _heard(name: _Name, windows: Sequence[WindowInfo]) -> list[WindowInfo]:
    """Yazımı hiçbir pencereye uymayan adın okunuşuyla, olmazsa içindekiyle anlattıkları."""
    found = _sounds([name.text], windows, whole=not (name.titled or name.sure))
    if not found and name.titled:  # "One Piece'i 2. ekrana al"
        words = {word for word in fold(name.text).split() if len(word) > 2}
        found = [w for w in windows if words and words <= set(re.findall(r"\w+", fold(w.title)))]
        # "Google Chrome" google sitesi değildir.
        if not found and not words & {*_BROWSERS, "edge"} and _PAGE.search(fold(name.text)):
            found = [w for w in windows if _app(w) in _BROWSERS]
    return found if len({_key(w) for w in found}) == 1 else []


def _overlap(goal: str, window: WindowInfo) -> int:
    words = set(re.findall(r"\w+", goal.casefold()))
    return len(words & set(re.findall(r"\w{3,}", window.title.casefold())))


def meant_windows(
    goal: str, windows: Sequence[WindowInfo], front: WindowInfo | None, *, loose: bool,
    names: Sequence[_Name] = (),
) -> list[WindowInfo]:
    """Cümlenin anlattığı uygulamanın açık pencereleri; adı geçmiyor ya da belirsizse boş.

    `front`: iş söylenmeden kalırsa üzerinde çalışılacak pencere. `loose`: ekran seçiliyken
    "One Piece sekmesi", "animeyi başlat" önde sekmesiz uygulama varsa tarayıcıyı anlatır; seçim
    yokken yalnız Artemis öndeyse öyledir, yoksa kullanıcının baktığı pencere bırakılırdı.
    `names`: uygulama adı olarak söylenenler; yazımı tutmayan ad okunuşundan aranır."""
    words = set(re.findall(r"\w+", goal.casefold()))

    def said(name: str) -> bool:  # ekli yazım da sayılır: "painti", "whatsappta"
        return len(name) > 3 and any(word.startswith(name) for word in words)

    named = {_app(w) for w in windows if said(_app(w))}
    if not named:  # süreç adı mspaint/ApplicationFrameHost olabilir: "Adsız - Paint" sonu
        windows = [w for w in windows if said(_tail(w))] or windows
        named = {_app(w) for w in windows if said(_tail(w))}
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
    if not named:
        return next(filter(None, (_heard(name, windows) for name in names)), [])
    found = [w for w in windows if _app(w) in named]
    page = _PAGE.search(fold(goal))
    if len(named) > 1 and named <= _BROWSERS and page and page["site"]:
        # İki tarayıcıdan YouTube açık olan.
        found = [w for w in found if page["site"] in fold(w.title)]
    return found if len({_app(w) for w in found}) == 1 else []


def _by_name(
    name: _Name, windows: Sequence[WindowInfo], front: WindowInfo | None = None
) -> list[WindowInfo]:
    return meant_windows(name.text, windows, front, loose=True, names=[name])


def _fits(name: _Name, window: WindowInfo) -> bool:
    return bool(_overlap(name.text, window) or _by_name(name, [window]))


def pick_window(goal: str, windows: Sequence[WindowInfo]) -> WindowInfo | None:
    """Hedefte adı geçen uygulamanın açık penceresi; öndeyse, yoksa ya da belirsizse None.

    Küçük model `window_list` + `window_control` zincirini kurmadan `computer_use` çağırıyor;
    oturum da öndeki yanlış pencerede çalışıyordu (`gercek_hayat`, 2026-12-23)."""
    front = next((w for w in windows if w.active), None)
    found = meant_windows(goal, windows, front, loose=False, names=[n for n, _ in _called(goal)])
    if not found or any(w.active for w in found):
        return None
    return max(found, key=lambda w: _overlap(goal, w))


def window_names(text: str) -> list[_Name]:
    """Pencere adı beklenen yerlerde söylenenler."""
    folded = fold(text)
    if len(text) > 500 or _EXCEPT.search(folded):  # yapıştırılmış metin; "Brave hariç hepsini"
        return []
    moves = [m for m in _PLACE.finditer(folded) if m["move"] and not m["look"]]
    around = [_split(text, folded, m) for m in (*moves, *_FRONT.finditer(folded))]
    names = [n for before, name, _ in around if (n := _name(name or before, moved=True))]
    known = {name.text for name in names}  # "Cloud uygulamasını öne getir" iki kalıba da uyar
    return names + [name for name, _ in _called(text) if name.text not in known]


def right_window(
    text: str, windows: Sequence[WindowInfo], chosen: int
) -> WindowInfo | None:
    """Modelin seçtiği pencere söylenen ad değilse doğrusu; emin olunamıyorsa None.

    Küçük model "Cloud"u listede bulamayınca Artemis'i taşıyıp "doğrulandı" dedi (2026-12-25).
    Söylenen ad açık hiçbir pencereye uymuyorsa `NoWindow`: başka pencereye dokunulmaz."""
    picked = next((w for w in windows if w.id == chosen), None)
    found: list[WindowInfo] = []
    lost: list[_Name] = []
    words = [m[0] for m in _words(text)]
    own = picked is not None and _own(_app(picked))
    here = _HERE.search(fold(text)) is not None
    for name in window_names(text):
        if picked and not (own or name.titled or name.sure) and _VIDEO_WORDS.search(name.text):
            continue  # "filmi tam ekran yap": video tarayıcıda olmayabilir
        if some := _by_name(name, windows, picked):
            found += some
            words = [word for word in words if word not in fold(name.text).split()]
        else:
            lost.append(name)
    if picked is not None:
        if picked in found or (not own and _mentions(words, picked)):
            return None
        for name in lost:
            if name.sure and (own or not here) and not _fits(name, picked):
                raise _missing(name)
    if len({_key(w) for w in found}) == 1 and not lost:
        return max(found, key=lambda w: _overlap(text, w))
    if picked is not None and found and (own or not lost):
        raise _missing(None)  # birkaç ad söylendi, seçilen hiçbiri değil
    return None


def other_window(text: str, does: str, title: str, exe: str) -> bool:
    """"Discord'u kapat" denmişken öndeki pencere başkası mı. `does`: "close" ya da "shrink".

    Model açık olmayan uygulamanın yerine öndekini, işi bitirince de alttakini kapatabilir."""
    front = WindowInfo(0, title, _stem(exe), True)
    said = window_names(text)
    names = [name for name, asked in _called(text) if said and asked == does and name.sure]
    if not names or _HERE.search(fold(text)) or any(_fits(name, front) for name in names):
        return False
    known = " ".join(fold(name.text) for name in said).split()
    rest = [m[0] for m in _words(text) if m[0] not in known]  # "Discord'u ve Brave'i kapat"
    return not _mentions(rest, front)


@dataclass(frozen=True)
class Place:
    """Cümlede söylenen ekran."""

    index: int  # 1 tabanlı; 0: böyle bir ekran yok ya da belirsiz; -1: "öne getir", ekransız
    rest: str  # modele kalan iş; boşsa yalnız pencere yerleştirilir
    moved: str | None = None  # "Brave'i 2. ekrana al" içindeki "Brave'i"
    near: int = 0  # "2. ekrandaki Brave'i öne getir": hangi Brave


def read_place(goal: str, monitors: Sequence[Rect], current: int) -> Place | None:
    """"Diğer ekranda ...", "X'i 2. ekrana al", "X'i öne getir"; yoksa None. `current`: şimdiki."""
    folded = fold(goal)
    said = _find_place(folded)
    if said is None:
        return _raised(goal, folded)
    if said["other"]:
        index = 3 - current if len(monitors) == 2 else 0
    elif said["right"] or said["left"]:
        edge = (max if said["right"] else min)(monitors, key=lambda m: m[0])
        index = list(monitors).index(edge) + 1
    else:
        index = next(n for n in (1, 2, 3) if said[f"n{n}"])
    index = index if index <= len(monitors) else 0
    if (said["suffix"] or "").startswith("ki"):  # "diğer ekrandaki Cloud'u öne getir"
        raised = _raised(goal, folded)
        if raised is not None and _name(raised.moved or ""):
            return replace(raised, near=index)
    if said["move"] is None:
        # Pencere öne alınınca "diğer ekran" öbür taraf olur; model geri dönmesin.
        front = "front window"
        if said["suffix"] is not None:
            front = "öndeki pencerede" + goal[slice(*said.span("suffix"))]
        return Place(index, goal[: said.start()] + front + goal[said.end() :])
    before, moved, after = _split(goal, folded, said)
    rest = ", ".join(part for part in (before, after) if part)
    moved = moved or before  # "Brave'i aç ve 2. ekrana al": önceki cümlecikte anılandır
    left = fold(rest)
    alone = rest == moved and _FRONT.search(left) and not _BREAK.search(left)
    if alone or _FRONT.fullmatch(left):
        rest = ""  # taşınan pencere zaten öne alınır
    return Place(index, rest, None if said["look"] else moved)


def _raised(goal: str, folded: str) -> Place | None:
    """"X'i öne getir"; öncesinde iş varsa ("Brave'i aç ve öne getir") sırayı model yürütür."""
    said = _FRONT.search(folded)
    if said is None:
        return None
    before, moved, after = _split(goal, folded, said)
    if _WORK.search(fold(moved)):
        return None
    if not (before or moved) and _OBJECT.search(fold(after)):  # "öne getir Discord'u"
        return Place(-1, "", after)
    if not moved and re.search(r"[’']\w+$", before):  # araya virgül girmiş: "Cloud'u, öne getir"
        return Place(-1, after and f"{before}, {after}", before)
    return None if before else Place(-1, after, moved)


def _split(goal: str, folded: str, said: re.Match[str]) -> tuple[str, str, str]:
    """Pencere sözünün çevresi: (önceki iş, pencerenin adı, sonraki iş)."""
    start = max((m.end() for m in _BREAK.finditer(folded, 0, said.start())), default=0)
    before = _TAIL.sub("", goal[:start]).strip(_LOOSE)
    name = _name(before)
    if name is None or _own(name.text):  # "Artemis, ...", "Tamam, ...": iş değil
        before = ""
    after = _LEAD.sub("", goal[said.end() :].strip(_LOOSE)).strip(_LOOSE)
    if all(word in _THIS or _own(word) for word in re.findall(r"\w+", fold(after))):
        after = ""  # "... öne getir lütfen"
    return before, goal[start : said.start()].strip(), after


@dataclass
class Target:
    """Oturumun hedefi: kalan iş, pencere ve (seçildiyse) ekran."""

    goal: str
    screen: int = 0
    window: WindowInfo | None = None
    move: bool = False
    asked: bool = False  # bu ekrana alınması istendi: sonraki işler de orada
    pet: int = 0  # petin taşınacağı ekran
    known: frozenset[int] = frozenset()
    ready: bool = False  # önde açık iletişim kutusu: zaten önde, öne alınmaz
    problem: str = ""  # denetim kaydı için gerçek neden


def front_screen(windows: Sequence[Any], monitors: Sequence[Rect]) -> int:
    """Artemis dışındaki en üst pencerenin ekranı; pencere yoksa ana ekran."""
    rects = (w.rect for w in windows if w.pid != os.getpid())
    return next((monitor_index_for_rect(rect, list(monitors)) for rect in rects), 1)


def _is_inside(moved: str, window: WindowInfo) -> bool:
    """Taşınan pencere, istenen onun içindeki: sekme, sohbet, görünmeyen site."""
    page = _PAGE.search(fold(moved))
    hidden = page is not None and page["site"] and page["site"] not in fold(window.title)
    return bool(hidden or _TAB_WORDS.search(moved) or _WITHIN.search(fold(moved)))


async def choose_target(
    goal: str, screen: int, backend: Any, control: SystemControl | None
) -> Target:
    """Pencereyi ve ekranı seçer; oturum Artemis'i gizlemeden önce çağrılır (ön plan değişir).

    `screen`: ayardaki ekran (0: öndeki pencere). Bulunamazsa `NoWindow`."""
    goal = in_turkish(goal)
    if control is None:
        return Target(goal)  # sahte ekranlı ölçüm gerçek pencere görmez
    lost = t(
        "O ekranda çalışabileceğim açık bir pencere bulamadım. Pencereyi aç ya da adını söyle."
    )
    unread = t("Açık pencereleri okuyamadım; yeniden söyle.")
    asked = bool(screen or _PLACE.search(fold(goal)) or _FRONT.search(fold(goal)))
    try:
        outcome = await run_blocking(control.list_windows)
        if asked and outcome.status != "ok":  # "pencere yok" sanıp yanlış pencere seçilmesin
            raise NoWindow(unread)
        listed = list(outcome.windows)
        for name, does in _called(goal):
            if does != "shrink" or not name.sure:  # "Bluetooth'u kapat" pencere olmayabilir
                continue
            if outcome.status != "ok":
                raise NoWindow(unread)
            if _own(name.text) or not _by_name(name, listed):  # öndeki onun yerine küçülmesin
                raise _missing(name)
        if not asked:
            return Target(goal, window=pick_window(goal, listed))
        monitors = list(await run_blocking(backend.monitors))
        seen = [w for w in await run_blocking(backend.visible_windows) if w.pid != os.getpid()]
    except (AttributeError, OSError, RuntimeError, ValueError):
        if asked:
            raise NoWindow(unread) from None
        return Target(goal)
    try:
        focused, _ = await run_blocking(backend.foreground_window)
    except (AttributeError, OSError, RuntimeError):  # odak el değiştirirken okunamaz
        focused = 0
    where = {w.hwnd: monitor_index_for_rect(w.rect, monitors) for w in seen}  # üstteki önce
    if len(monitors) < 2 or screen > len(monitors):
        screen = 0  # seçilen ekran takılı değil
    current = screen or front_screen(seen, monitors)
    place = read_place(goal, monitors, current)
    raised = place is not None and place.index < 0  # "öne getir": seçili ekran yoksa taşınmaz
    if len(monitors) < 2 and not raised:
        place = None
    if place is None and not screen:
        return Target(goal, window=pick_window(goal, listed))
    index = screen if place is None or raised else place.index
    target = Target(
        goal if place is None else place.rest, index,
        known=frozenset(where) | {w.id for w in listed},
    )
    if not index and not raised:
        raise NoWindow(lost)
    moved = None if place is None else place.moved
    named = _name(moved or "", moved=True)
    if raised and named is None:  # "uygulamasını öne getir"
        raise _missing(None)
    if index and named is not None and _PET.fullmatch(fold(named.text)):
        # Petin gideceği ekran, kalan işin ekranı değildir.
        target = Target("")
        if place is not None and place.rest:
            target = await choose_target(place.rest, screen, backend, control)
        target.pet = index
        return target
    listed = [w for w in listed if _app(w) != "artemis"]
    # Sahipli pencere (ipucu balonu, sekme önizlemesi) en üstte görünür ama öne alınamaz:
    # `control_window` onu "bulunamadı" diye reddediyordu (2026-12-26).
    # Odaktaysa iletişim kutusudur.
    known = {w.id for w in listed}
    ids = [
        n for n in where
        if (n in known and moved is not None)
        or (where[n] == index and (n in known or n == focused))
    ]
    top = next((w for w in seen if ids and w.hwnd == ids[0]), None)
    front = None if top is None else WindowInfo(top.hwnd, top.title, _stem(top.exe), False)
    called = window_names(goal) if moved is None else [named] if named else []
    found = meant_windows(
        goal if moved is None else moved, listed, front, loose=True, names=called
    )
    if found:
        # Seçilen ekrandaki pencere önce gelir; başka ekrandaki ancak o yoksa çekilir.
        text, near = goal, (place.near if place else 0) or index
        target.window = max(found, key=lambda w: (where.get(w.id) == near, _overlap(text, w)))
        target.move = index > 0 and where.get(target.window.id) != index
        target.asked = index > 0 and moved is not None
        if moved is not None and _is_inside(moved, target.window):
            target.goal = ", ".join(part for part in (f"{moved} aç", target.goal) if part)
        return target
    if named is not None:
        raise _missing(named)
    if front is None:
        raise NoWindow(lost)
    target.window = front
    target.move = where[front.id] != index
    target.ready = front.id not in known
    return target


async def bring(target: Target, control: SystemControl) -> str | None:
    """Pencereyi gerekirse seçilen ekrana çeker, sonra öne alır; olmadıysa nedeni."""
    window = target.window
    if window is None or target.ready:
        return None
    try:
        if target.move:
            moved = await run_blocking(
                control.control_window, window.id, "move_to_screen", screen=target.screen
            )
            if moved.status != "ok":
                return t("Pencereyi {n}. ekrana alamadım.").format(n=target.screen)
        for wait in (0.3, 0.0):  # Windows odağı anlık engelleyebilir: bir kez daha denenir
            outcome = await run_blocking(control.control_window, window.id, "focus")
            if outcome.status == "ok":
                return None
            await asyncio.sleep(wait)
        target.problem = f"{outcome.message} ({window.process})"
    except (AttributeError, OSError, RuntimeError, ValueError) as error:
        target.problem = type(error).__name__
    return t("Pencereyi öne getiremedim.")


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
        listed = {w.id for w in (await run_blocking(control.list_windows)).windows}
        for w in seen:  # sahipli pencere (ipucu balonu) öne alınamaz, atlanır
            if w.hwnd in listed and monitor_index_for_rect(w.rect, monitors) == target.screen:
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
