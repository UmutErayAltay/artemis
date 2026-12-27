"""Video sarma için Türkçe/İngilizce zaman ifadesi ayrıştırıcısı (issue #120).

Küçük model aritmetik yapamaz; kullanıcının sözünü olduğu gibi verir, saniyeyi kod hesaplar.
Kural: "3.30" ve "3:30" 3 dakika 30 saniyedir ("saat" birimiyle 3 saat 30 dakika).
Ayrıştırıcı katıdır: tanımadığı tek sözcük bile (ör. "ileri", "geri") reddettirir, çünkü
göreli bir isteği mutlak konum sanmak yanlış yere sarar.
"""

from __future__ import annotations

import re

_MAX_SECONDS = 24 * 3600

_ONES = {
    "sıfır": 0, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "dörd": 4, "beş": 5, "altı": 6,
    "yedi": 7, "sekiz": 8, "dokuz": 9,
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9,
}
_TENS = {
    "on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_TEENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_ORDINAL = re.compile(r"(?:[ıiuü]?nc[ıiuü])$")
# Uzun ad önce: "sa" "saniye"yi, "s" "sn"yi yutmasın (tam eşleşme zaten ister).
_UNIT = re.compile(
    r"(?:(?P<h>saat|sa|hours?|hrs?|h)|(?P<m>dakika|dk|minutes?|mins?|m)|"
    r"(?P<s>saniye|sn|seconds?|secs?|s))"
    r"(?:y[ae]|[ae]|d[ae]|n[ıi]n|s[ıi](?:n[ae])?)?"
)
_SCALE = {"h": 3600, "m": 60, "s": 1}
_FILLER = frozenset({
    "kadar", "arası", "arasını", "arasında", "arasına", "from", "between", "at", "the", "ve",
    "and",
})


def _words_to_numbers(tokens: list[str]) -> list[str]:
    out: list[str] = []
    tens_open = False
    for token in tokens:
        word = _ORDINAL.sub("", token) or token
        if word in _ONES:
            if tens_open:
                out[-1] = str(int(out[-1]) + _ONES[word])
            else:
                out.append(str(_ONES[word]))
            tens_open = False
        elif word in _TENS or word in _TEENS:
            out.append(str(_TENS.get(word, _TEENS.get(word))))
            tens_open = word in _TENS
        else:
            out.append(token)
            tens_open = False
    return out


def _clock(token: str, unit: str | None) -> int | None:
    match = re.fullmatch(r"(\d{1,3})[:.](\d\d)(?:[:.](\d\d))?", token)
    if match is None:
        return None
    first, second, third = (None if g is None else int(g) for g in match.groups())
    assert first is not None and second is not None
    if second >= 60 or (third is not None and third >= 60):
        return None
    if third is not None:
        return first * 3600 + second * 60 + third
    return (first * 60 + second) * (60 if unit == "h" else 1)


def _segment(tokens: list[str]) -> int | None:
    """Tek bir anın saniyesi; anlaşılmayan her şeyde None."""
    units = [m.lastgroup if (m := _UNIT.fullmatch(t)) else None for t in tokens]
    # "dakika 3.30" / "minute 3": birim önde.
    if len(tokens) == 2 and units[0] and not units[1]:
        tokens, units = tokens[::-1], units[::-1]
    if tokens and re.search(r"\d[:.]\d", tokens[0]):
        if len(tokens) > 2 or (len(tokens) == 2 and units[1] is None):
            return None
        return _clock(tokens[0], units[1] if len(tokens) == 2 else None)
    # "üç otuz" -> 3:30
    if len(tokens) == 2 and all(t.isdigit() for t in tokens) and len(tokens[1]) == 2:
        return _clock(f"{tokens[0]}:{tokens[1]}", None)
    total, last_scale, i = 0.0, 3600 * 60, 0
    while i < len(tokens):
        token = tokens[i]
        if token == "yarım":
            value = 0.5
        elif re.fullmatch(r"\d{1,5}(?:,5)?\.?", token):
            value = float(token.rstrip(".").replace(",", "."))
        else:
            return None
        i += 1
        if i < len(tokens) and tokens[i] == "buçuk":
            value, i = value + 0.5, i + 1
        unit = units[i] if i < len(tokens) else None
        if unit is None:
            # Yalnız "3 dakika 30" biçiminde sondaki sayı saniyedir; çıplak sayı belirsizdir.
            if last_scale != 60 or i < len(tokens) or value >= 60:
                return None
            scale = 1
        else:
            scale, i = _SCALE[unit], i + 1
        if scale >= last_scale:
            return None
        total, last_scale = total + value * scale, scale
    return int(total) if tokens else None


def parse_time_range(text: str) -> tuple[int, int | None] | None:
    """"3.30'dan 5.10'a kadar" -> (210, 310); "1 saat 2 dakika" -> (3720, None)."""
    clean = text.replace("İ", "i").lower().strip()
    between = clean.startswith("between ")
    # Ayrılma eki ("3.30'dan", "dakikadan") ve bağlaçlar aralığı böler.
    clean = re.sub(r"(?<=\S)(?<![\s'’])['’]?(?:dan|den|tan|ten)(?=\s|$)", " | ", clean)
    clean = re.sub(r"(?<!\w)(?:to|until|till|ile)(?!\w)|[-–—]", " | ", clean)
    if between:
        clean = re.sub(r"(?<!\w)and(?!\w)", " | ", clean)
    clean = re.sub(r"['’]\w+", " ", clean)
    # "an hour and a half" -> "1 buçuk hour"
    clean = re.sub(
        r"(?<!\w)(\w+) (hours?|minutes?) and a half(?!\w)",
        lambda m: f"{'1' if m[1] in ('a', 'an') else m[1]} buçuk {m[2]}", clean,
    )
    clean = re.sub(r"(?<!\w)and a half(?!\w)", " buçuk ", clean)
    clean = re.sub(r"(?<!\w)half an?(?!\w)", " yarım ", clean)
    clean = re.sub(r"(?<!\w)an?(?=\s+(?:half|hour|minute))", " 1 ", clean)
    clean = re.sub(r"(?<=\d)(?:st|nd|rd|th)(?!\w)", "", clean)
    # "3dk30sn" bitişik yazımı.
    clean = re.sub(r"(?<=\d)(?=[^\W\d])|(?<=[^\W\d_])(?=\d)", " ", clean)
    segments: list[int] = []
    for part in clean.split("|"):
        tokens = [t for t in re.findall(r"\d+(?:[:.,]\d+)*\.?|\w+|\S", part) if t not in _FILLER]
        tokens = [t for t in _words_to_numbers(tokens) if t != "."]
        if not tokens:
            continue
        # "3.30. dakika" -> sondaki sıra noktası saat biçimini bozmasın.
        tokens = [t.rstrip(".") if re.search(r"\d[:.]\d", t) else t for t in tokens]
        seconds = _segment(tokens)
        if seconds is None or seconds > _MAX_SECONDS:
            return None
        segments.append(seconds)
    if len(segments) == 1:
        return segments[0], None
    if len(segments) == 2 and segments[1] > segments[0]:
        return segments[0], segments[1]
    return None


def format_position(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"
