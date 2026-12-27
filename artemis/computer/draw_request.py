"""ADR 0102: "Paint'te kalp çiz" isteğini cümleden okur (ağsız, modelsiz).

Yalnız tek başına bir çizim isteği tanınır; "altını çiz", "tabloyu çiz" ya da yanında başka iş
isteyen cümle None döner ve olağan ekran oturumuna gider.
"""

from __future__ import annotations

import re
from typing import NamedTuple


class DrawRequest(NamedTuple):
    subject: str  # boş: "başka bir tane çiz"
    web: bool = False  # "internetten bul"
    another: bool = False


_ASK = (
    r"(?:sene|in(?:iz)?|iver(?:sene)?|elim|er m[ıi]s[ıi]n(?:[ıi]z)?|"
    r"ebilir m[ıi]s[ıi]n(?:[ıi]z)?|dir(?:sene|ir m[ıi]s[ıi]n(?:[ıi]z)?)?)?"
)
_DRAW = re.compile(rf"(?<!\w)[çc]iz{_ASK}(?!\w)")
# İngilizcede fiil baştadır; "click the draw button", "don't draw", "draw.io" çizim isteği değildir.
_DRAW_EN = re.compile(
    r"^(?:(?:hey|artemis|please|now|then|and|can you|could you|will you|open (?:ms )?paint|"
    r"in (?:ms )?paint)[\s,]+)*(?:draw|(?:paint|sketch)(?= (?:me )?an? ))\s+(.+)$"
)
_APP = re.compile(
    r"(?<!\w)(?:ms )?paint(?:['’ ]?(?:in|i|ı|te|de|ta|da|e|a|teki))?(?!\w)"
    r"(?:\s+(?:uygulama|program)\w*)?"
)
_WEB = re.compile(r"(?<!\w)(?:internet|web|google)['’ ]?(?:[td][ea]n?)(?!\w)")
_ANOTHER = re.compile(
    r"(?<!\w)(?:(?:başka|farklı)(?:s[ıi]n[ıi])?|yenisini|bir daha|yeniden|tekrar|another)(?!\w)"
)
# Konuyu değiştirmeyen sözler; kalan sözcükler konudur.
_FILLER = re.compile(
    r"(?<!\w)(?:artemis|lütfen|bana|bize|şimdi|hadi|haydi|tamam|sonra|ardından|da|de|bir|bi|tane|"
    r"şu|şöyle|güzel|basit|resmi(?:ni)?|resim|çizimi(?:ni)?|emojisi(?:ni)?|şekli(?:ni)?|figürü(?:nü)?|"
    r"aç(?:ıp|ar mısın|sana)?|bul(?:up|ur musun)?|bak(?:ıp)?|onu|onun|içine|oraya|buraya|ekrana|"
    r"sayfaya|tuvale|fareyle|mouse ile|fare ile|bilgisayarı kullanarak|computer use ile|"
    r"an?|the|me|please|picture of|in|on|open|from)(?!\w)"
)
# "Altını çiz" biçimlendirme, "grafik çiz" veri işidir; başka uygulamanın adı geçiyorsa Paint
# açılmaz; ikinci bir fiil kalmışsa cümle yalnız çizim istemiyordur.
_NOT_A_DRAWING = re.compile(
    r"(?<!\w)(?:alt|üst|üzer)(?:ı|i|ü|u)?n[ıiuü](?!\w)|"
    r"(?<!\w)(?:şema|grafi[kğ]|tablo|diyagram|çizgi(?!\s+(?:film|roman))|rota|akış|"
    r"photoshop|krita|gimp|figma|canva|word|excel|powerpoint|blender|autocad)\w*|"
    r"(?<!\w)(?:neden|niye|nasıl|kim|what|why|how|chart|diagram|graph|line|plan[ıi]?|"
    r"outline|proposal|ideas?|strategy|situation|summary|essay|report|wall|fence|"
    r"kapat|git|yaz|tıkla|kaydet|sil|gönder|boya|başlat|oynat|dur|yapma|sakın)(?!\w)|"
    r"\w['’][dt][ea](?!\w)|\d{3,}"
)
_MAX_WORDS = 6


def lower_tr(text: str) -> str:
    return " ".join(text.replace("İ", "i").replace("I", "ı").lower().split())


def drawing_request(text: str) -> DrawRequest | None:
    """Cümle tek başına bir çizim isteğiyse konusu; değilse None."""
    lowered = lower_tr(text)
    english = _DRAW_EN.match(" ".join(text.lower().split()))
    if english is not None:
        rest = english[1]
    else:
        found = list(_DRAW.finditer(lowered))
        if len(found) != 1:
            return None
        before, after = lowered[: found[0].start()], lowered[found[0].end() :]
        # Fiilden sonra konu gelmez: "kalp çiz, sonra kaydet" yalnız çizim değildir.
        if _FILLER.sub(" ", _APP.sub(" ", after)).strip(" .,!?;:…-"):
            return None
        rest = before
    web, another = _WEB.search(rest) is not None, _ANOTHER.search(rest) is not None
    for pattern in (_APP, _WEB, _ANOTHER):
        rest = pattern.sub(" ", rest)
    if _NOT_A_DRAWING.search(rest):
        return None
    subject = " ".join(_FILLER.sub(" ", re.sub(r"[.,!?;:…\"]", " ", rest)).split())
    subject = re.sub(r"^(?:(?:ve|and)(?: |$))+|(?:(?:^| )(?:ve|and))+$", "", subject)
    if len(subject.split()) > _MAX_WORDS or not (subject or another):
        return None
    return DrawRequest(subject[:80], web, another)
