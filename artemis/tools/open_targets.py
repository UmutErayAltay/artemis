""" "X'i aç" ne demek: açık pencereye dönmek mi, site mi, yeni uygulama mı (2026-12-24).

Yerel metin modeli her "aç" isteğinde önce `open_application` çağırıyor (23 ekran isteğinin 10'u):
Brave açıkken boş pencere açıldı, "YouTube" ve "One Piece" uygulama sanıldı. Karar burada,
kullanıcının kendi sözünden verilir; model yalnız aracı çağırır.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from artemis.tools.system_control import WindowInfo

_FOLD = str.maketrans("ıçğöşü", "icgosu")
# Adresler sabittir: kullanıcıdan ya da ekrandan gelen metin adrese girmez.
SITES = {
    "youtube": "https://www.youtube.com/",
    "gmail": "https://mail.google.com/",
    "google": "https://www.google.com/",
    "github": "https://github.com/",
    "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/",
    "twitter": "https://x.com/",
    "reddit": "https://www.reddit.com/",
    "netflix": "https://www.netflix.com/",
    "twitch": "https://www.twitch.tv/",
    "chatgpt": "https://chatgpt.com/",
}
# "youtube u aç", "YouTube'a gir", "youtube ana sayfasını açar mısın"; "açık", "açma" değil.
_ASKS_SITE = re.compile(
    rf"(?<!\w)({'|'.join(SITES)})(?:\W?y?[aeiu])?(?: (?:ana ?)?(?:sayfa|site)s?i?n?[iae]?)? "
    r"(?:ac|git|gir)(?:sana|sene|ip|[ie]r misin|ar misin|iver|in|arak|erek)?(?!\w)"
)
# İngilizcede emir başta durur; "open google chrome", "don't open youtube" site değildir.
_ASKS_SITE_EN = re.compile(
    r"^\W*(?:(?:artemis|ok|okay|hey|now|please|can you|could you|will you)\W+)*"
    rf"(?:open(?: up)?|launch|go to|visit) (?:the )?({'|'.join(SITES)})(?:\.com)?"
    r"(?: (?:website|site|home ?page))?"
    r"(?=\W*$| (?:for me|please|now|and|then)(?!\w)| ?[,.;!?])"
)
_NEW_WINDOW = re.compile(r"(?<!\w)(?:yeni (?:bir )?pencere|bir (?:tane )?daha|new window|another)")
_PAGE_WORDS = re.compile(
    r"(?<!\w)(?:anime|dizi|film|video|bolum|sekme|site|(?:ana ?)?sayfa|tarayici|browser|"
    rf"brave|chrome|edge|firefox|opera|vivaldi|{'|'.join(SITES)})"
)
_BROWSERS = frozenset({"brave", "chrome", "msedge", "firefox", "opera", "vivaldi"})


def _folded(text: str) -> str:
    return text.replace("İ", "i").replace("I", "i").lower().translate(_FOLD)


def site_asked(text: str) -> tuple[str, str] | None:
    """Kullanıcı bilinen bir siteyi açmayı istediyse (ad, adres)."""
    found = _ASKS_SITE.search(_folded(text)) or _ASKS_SITE_EN.search(_folded(text))
    return (found[1], SITES[found[1]]) if found else None


def names_site(name: str, site: str) -> bool:
    return re.sub(r"\W|com$", "", _folded(name)).removeprefix("www") == site


def names_browser(name: str) -> bool:
    return re.search(r"brave|chrome|edge|firefox|opera|vivaldi", _folded(name)) is not None


def about_a_page(text: str) -> bool:
    """İstek tarayıcıdaki bir içerikle mi ilgili (site, sekme, video, dizi…)."""
    return _PAGE_WORDS.search(_folded(text)) is not None


def open_window_for(
    process: str, windows: Sequence[WindowInfo], text: str
) -> WindowInfo | None:
    """Uygulamanın istekle en çok örtüşen açık penceresi; yeni pencere istendiyse None."""
    if not process or _NEW_WINDOW.search(_folded(text)):
        return None

    def stem(name: str) -> str:
        return name.casefold().removesuffix(".exe")

    words = set(re.findall(r"\w{3,}", _folded(text)))
    # Eşitlikte listedeki ilk pencere (en üstteki) kalır.
    return max(
        (w for w in windows if stem(w.process) == stem(process)),
        key=lambda w: len(words & set(re.findall(r"\w{3,}", _folded(w.title)))),
        default=None,
    )


def is_default_browser(process: str) -> bool:
    """Bağlantılar bu tarayıcıda mı açılır; değilse site başka tarayıcıya giderdi."""
    name = process.casefold().removesuffix(".exe")
    if sys.platform != "win32" or name not in _BROWSERS:
        return False
    import winreg

    path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return str(winreg.QueryValueEx(key, "ProgId")[0]).casefold().startswith(name)
    except OSError:
        return False
