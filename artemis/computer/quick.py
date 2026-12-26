"""Sık ekran komutlarını modele sormadan okur (ADR 0104).

"3. sekmeye geç", "One Piece sekmesini aç", "tam ekran" gibi işlerde model iki üç kez çağrılıyor,
bir adımlık iş ortanca 21 sn sürüyordu (2026-12-26). Kalıp dışı her söz modele kalır.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from artemis.computer.navigation import _fold as fold
from artemis.computer.windows import UiElement

Kind = Literal["tab", "new_tab", "fullscreen", "windowed", "play", "title_key", "page_key"]

_FORM = (
    r"(?:sana|sene|y?[iu]n(?:iz)?|y?[iu]ver(?:sene)?|"
    r"(?:[aeiu]?r|y?[ae]bilir) m[iu]s[iu]n(?:iz)?)?"
)
_GO = rf"(?:ac|gec|git|gid|gel|gir|don|sec|tikla|getir){_FORM}"
_ENDS = " \t.,;:!?…\"“”"
_FILL = r"(?:simdi|hadi|tamam|artemis|lutfen|bana|bir de|bide|artik|sonra|ardindan|oradan)"
_LEAD = re.compile(rf"^(?:{_FILL}\W+)+")
_TAIL = re.compile(rf"(?:\W+{_FILL})+$")
# "açıp animeyi başlat" → "ac, animeyi baslat"
_GERUND = re.compile(
    r"(?<!\w)(ac|gec|gid|gir|don|sec|al|yap|baslat|oynat|tikla)(?:y?[iu]p|y?arak|erek)(?!\w)"
)
_SPLIT = re.compile(
    r"\s*(?:[,;]|(?<!\d)[.!?](?=\s))\s*(?:(?:ve|sonra|ardindan)\s+)*|"
    r"\s+(?:(?:ve|ondan sonra|sonra|ardindan)\s+)+"
)
_WHERE = (
    r"(?:(?P<app>brave|chrome|edge|firefox|opera|vivaldi|tarayici)"
    r"(?:\W?[dt][ae](?:ki)?|\W?(?:n?in )?penceresinde(?:ki)?)\s+)?(?:acik(?: olan)?\s+)?"
)
_NUMBERS = {
    "ilk": 1, "birinci": 1, "ikinci": 2, "ucuncu": 3, "dorduncu": 4, "besinci": 5, "altinci": 6,
    "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10, "son": 1,
}
_NTH_TAB = re.compile(
    rf"{_WHERE}(?:(?P<side>(?:en )?(?:sag|sol|bas|son)[dt]an)\s+)?"
    rf"(?P<n>\d{{1,2}}|{'|'.join(_NUMBERS)})(?P<nth>\W?[iu]?nc[iu]|\.)?\W{{0,2}}\s*"
    rf"sekme(?P<case>y[ei]|sin[ei])?\s+{_GO}"
)
_EDGE_TAB = re.compile(rf"{_WHERE}en (?P<side>sag|sol)daki sekme(?:y[ei])?\s+{_GO}")
_NEW_TAB = re.compile(rf"{_WHERE}yeni (?:bir )?sekme(?:y[ei])? ac{_FORM}")
_NEXT_TAB = re.compile(rf"{_WHERE}(?P<way>sonraki|siradaki|onceki) sekme(?:y[ei])?\s+{_GO}")
_NAMED_TAB = re.compile(
    rf"{_WHERE}(?P<name>\w.{{1,60}}?)(?: (?:acik )?oldugu)?\s+sekme(?:sin[ei]|y[ei])\s+{_GO}"
)
_VIDEO = r"(?:video|anime|dizi|film|bolum)(?:y?[iu]|y?[ae])"
_FULL = re.compile(
    rf"{_WHERE}(?:(?:{_VIDEO}|bunu|onu|sayfayi|ekrani) )?tam ekran(?:[iae]|da)?"
    rf"(?: (?:moduna|modunda|olarak))?"
    rf"(?: (?:al|yap|gec|getir|ac|cevir|buyut|ol|izle){_FORM})?"
)
_WINDOWED = re.compile(rf"(?:{_VIDEO} )?tam ekran(?:dan|i)? (?:cik|kapat){_FORM}")
_PLAY = re.compile(
    rf"{_WHERE}(?:(?:bu|su|o) )?{_VIDEO}(?: d[ae])? (?:baslat|oynat){_FORM}"
)
_PAGE = re.compile(
    r"(?:(?:sayfayi|sayfada|ekrani|biraz|daha|bi) )*(?P<way>asagi|yukari)(?:y[ae])?"
    rf"(?: (?:kaydir|in|cik|git){_FORM})?"
)
_PAGE_END = re.compile(
    rf"(?:sayfanin )?en (?P<way>alt|ust|son|bas)(?:t?[ae]|[iu]?n[ae])? (?:kaydir|in|cik|git){_FORM}"
)
_BACK = re.compile(rf"(?:bir )?(?:onceki sayfaya|geri) (?:don|git|gid){_FORM}")
_MEDIA = re.compile(
    rf"{_WHERE}(?:(?P<video>{_VIDEO}|bunu|onu)(?: d[ae])? )?"
    rf"(?:(?P<pause>durdur|duraklat)|devam et(?:tir)?|surdur){_FORM}"
)
_NOT_NAME = frozenset({
    "yeni", "sonraki", "onceki", "siradaki", "diger", "obur", "oteki", "bu", "su", "o", "bir",
    "ilk", "son", "her", "tum", "butun", "kapali", "kapatilan", "yandaki", "sagdaki", "soldaki",
    "sagdan", "soldan", "sag", "sol", "yan", "ekrandaki", "ekranda", "penceresindeki",
    "gizli", "bos",
})
_GENERIC = re.compile(r"(?:anime|dizi|film|video|site|sayfa)\w*")


@dataclass
class Quick:
    """Tek yan cümle; `tried`: girdi gönderildi, yalnız sonucuna bakılır."""

    kind: Kind
    words: tuple[str, ...] = ()  # adıyla istenen sekme
    number: int = 0  # sırayla istenen sekme; eksi: sağdan
    keys: str = ""
    app: str = ""  # söylenen tarayıcı
    tried: bool = False


def _clause(text: str) -> Quick | None:
    if found := _NTH_TAB.fullmatch(text):
        raw, side = found["n"], found["side"] or ""
        number = int(raw) if raw.isdigit() else _NUMBERS[raw]
        back = "sag" in side or "son" in side or (raw == "son" and not side)
        if not number or (raw.isdigit() and not (found["nth"] or found["case"])):
            return None  # "2 sekme aç" iki yeni sekme istiyor
        return Quick("tab", number=-number if back else number, app=found["app"] or "")
    if found := _EDGE_TAB.fullmatch(text):
        return Quick("tab", number=-1 if found["side"] == "sag" else 1, app=found["app"] or "")
    if found := _NEW_TAB.fullmatch(text):
        return Quick("new_tab", keys="ctrl+t", app=found["app"] or "")
    if found := _NEXT_TAB.fullmatch(text):
        keys = "ctrl+pageup" if found["way"] == "onceki" else "ctrl+pagedown"
        return Quick("title_key", keys=keys, app=found["app"] or "")
    if found := _NAMED_TAB.fullmatch(text):
        words = _name_words(found["name"])
        return Quick("tab", words=words, app=found["app"] or "") if words else None
    if _WINDOWED.fullmatch(text):
        return Quick("windowed", keys="f")
    if found := _FULL.fullmatch(text):
        return Quick("fullscreen", keys="f", app=found["app"] or "")
    if found := _PLAY.fullmatch(text):
        return Quick("play", app=found["app"] or "")
    if found := _PAGE_END.fullmatch(text):
        return Quick("page_key", keys="end" if found["way"] in ("alt", "son") else "home")
    if found := _PAGE.fullmatch(text):
        return Quick("page_key", keys="pagedown" if found["way"] == "asagi" else "pageup")
    if _BACK.fullmatch(text):
        return Quick("title_key", keys="alt+left")
    return None


def _name_words(name: str) -> tuple[str, ...]:
    words = re.findall(r"\w+", re.sub(r"['’]\w{1,4}(?!\w)", "", name))
    if _NOT_NAME.intersection(words):
        return ()
    named = [word for word in words if not _GENERIC.fullmatch(word)]
    if len(named) > 1 and named[-1] in ("in", "un", "nin", "nun", "i", "u", "de", "da"):
        named.pop()
    return tuple(named) if sum(map(len, named)) >= 3 else ()


def read_quick(goal: str) -> tuple[list[Quick], bool]:
    """Baştaki kalıba uyan yan cümleler ve geriye modele kalan iş olup olmadığı."""
    steps: list[Quick] = []
    text = _GERUND.sub(r"\1,", fold(" ".join(goal.split())))
    for part in _SPLIT.split(text):
        clause = _TAIL.sub("", _LEAD.sub("", part.strip(_ENDS))).strip(_ENDS)
        if not clause:
            continue
        step = _clause(clause)
        if step is None:
            return steps, True
        steps.append(step)
    return steps, False


def media_request(goal: str) -> tuple[str, str] | None:
    """"Videoyu durdur" → ("pause", "video"): Windows medya oturumuna gider, ekrana bakılmaz.

    Nesnesiz "devam et" süren işe de söylenmiş olabilir; yalnız "durdur" tek başına yeter."""
    text = _TAIL.sub("", _LEAD.sub("", fold(" ".join(goal.split())).strip(_ENDS))).strip(_ENDS)
    found = _MEDIA.fullmatch(text)
    if found is None:
        return None
    if found["pause"]:
        return "pause", "video" if found["video"] else "auto"
    return ("play", "video") if found["video"] else None


def tab_strip(elements: Sequence[UiElement]) -> list[UiElement]:
    """Pencerenin sekme şeridi, soldan sağa; sayfanın kendi sekmeleri (daha aşağıda) girmez."""
    tabs = sorted((e for e in elements if e.kind == "TabItem"), key=lambda e: e.rect[0])
    return [e for e in tabs if e.rect[1] - min(t.rect[1] for t in tabs) < 20]


def has_words(words: Sequence[str], title: str) -> bool:
    tokens = re.findall(r"\w+", fold(title))
    # Kısa sözcük tam uymalı: "sol", "Solo Leveling" değildir.
    return all(
        any(token == word or (len(word) > 3 and token.startswith(word)) for token in tokens)
        for word in words
    )


def find_tab(step: Quick, elements: Sequence[UiElement]) -> UiElement | None:
    """İstenen sekme; adı birden çok sekmeye uyuyorsa ya da yoksa None (karar modelin)."""
    tabs = tab_strip(elements)
    if step.number:
        index = step.number - 1 if step.number > 0 else step.number
        return tabs[index] if -len(tabs) <= index < len(tabs) else None
    hits = [tab for tab in tabs if has_words(step.words, tab.name)]
    return hits[0] if len(hits) == 1 else None


def shows_tab(title: str | None, tab_name: str) -> bool:
    """Pencere başlığı ("Ad - Brave") tıklanan sekmenin adıyla mı başlıyor.

    Sekme adının sonuna tarayıcı "ses çalıyor" gibi durum ekler; başları karşılaştırılır."""
    page = "".join(re.findall(r"\w", fold((title or "").rsplit(" - ", 1)[0])))
    name = "".join(re.findall(r"\w", fold(tab_name)))
    size = min(len(page), len(name), 40)
    return size >= 3 and page[:size] == name[:size]
