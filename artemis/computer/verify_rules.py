"""Bilgisayar kullanımı doğrulaması için dar kapsamlı, saf kural tabanlı veto.

Ekran görüntüsü almaz, model çağırmaz ve modül içe aktarımında Windows bağımlılığı taşımaz.
Yalnızca tekil, yalın `<hedef> <fiil>` kalıbına uyan hedefleri doğrulama anında gözlemlenen
UIA onay kutusu/anahtar durumlarıyla karşılaştırır. Birleşik karar yalnız veto eder; kalıp
dışı, eksik, belirsiz veya şüpheli her durumda görüş bildirmez (`None`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from artemis.computer.actions import mask_screen_secrets

TogglePolarity = Literal["on", "off"]

_KNOWN_TOGGLE_STATES: frozenset[str] = frozenset({"işaretli", "işaretsiz"})
_FOLD_TRANS = str.maketrans({"ı": "i", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})

# Tüm hedefin sonundaki dar fiil listesi (ASCII katlanmış metin üzerinde).
_TRAILING_VERB_RE = re.compile(
    r"\s+(?:"
    r"(?P<off>"
    r"devre\s+disi\s+birak(?:in(?:iz)?)?"
    r"|isaretini\s+kaldir(?:in(?:iz)?)?"
    r"|kapat(?:in(?:iz)?)?"
    r")|(?P<on>"
    r"etkinlestir(?:in(?:iz)?)?"
    r"|isaretle(?:yin(?:iz)?)?"
    r"|ac(?:in(?:iz)?)?"
    r"))$"
)
_GENERIC_VERB_RE = re.compile(r"^(?:ac|kapat)(?:in(?:iz)?)?$")

_PLAIN_WORD_RE = re.compile(r"^[a-zçğıöşü0-9]+(?:-[a-zçğıöşü0-9]+)*$")
_LAST_WORD_RE = re.compile(r"^[a-zçğıöşü0-9]+(?:-[a-zçğıöşü0-9]+)*(?:'[a-zçğıöşü]+)?$")
_APOSTROPHE_SUFFIX_RE = re.compile(r"(?<=[a-zçğıöşü0-9]{2})'[a-zçğıöşü]+$")

_CONNECTOR_WORDS: frozenset[str] = frozenset({
    "ve", "veya", "yahut", "yoksa",
    "sonra", "ardindan", "once",
    "ama", "fakat", "ancak", "lakin",
    "eger", "ise", "tekrar", "yeniden", "yerine",
})
_NEGATION_WORDS: frozenset[str] = frozenset({"degil", "mi", "mu"})
_CONDITIONAL_WORD_RE = re.compile(
    r"^[a-z0-9-]{2,}(?:sa|se|san|sen|sak|sek|saniz|seniz|salar|seler)$"
)
_TARGET_VERB_RE = re.compile(
    r"^(?:"
    r"ac|acin|aciniz|acip|acarak|acma\w*|actig\w*|actik\w*"
    r"|kapat\w*|etkinlestir\w*|isaretle\w*|kaldir\w*|birak\w*"
    r"|degistir\w*|dokun\w*|elleme\w*|oyna(?:ma\w*|yip|yarak)"
    r"|sec(?:in|iniz|ip|erek|me\w*)?"
    r"|[a-z]{3,}(?:madan|meden|arak|erek|mak|mek|mayi|meyi|maya|meye)"
    r"|alip|bakip|gecip|girip|gidip|yapip|verip|bulup|olup"
    r"|[a-z]{4,}(?:ip|up)"
    r"|al|bak|bekle|bul|dene|dedim|et|gec|gel|git|gir|kaydet|kontrol|oku|sil|tikla|uygula|yap|yaz"
    r"|ayarla|bagla|durdur"
    r")$"
)

_NON_TOGGLE_HEAD_PREFIXES: tuple[str, ...] = (
    "dosya", "klasor", "sekme", "sayfa", "pencere", "uygulama", "program",
    "bolum", "video", "baglanti", "link", "menu", "form", "belge", "tarayici", "site",
    "uyari", "diyalog",
)
_GENERIC_STOPWORDS: frozenset[str] = frozenset({
    "ayar", "ayari", "ayarlar", "ayarlari",
    "secenek", "secenegi", "secenekler", "secenekleri",
    "kutu", "kutusu", "kutusunu", "kutusunun", "kutular", "kutulari",
    "anahtar", "anahtari", "anahtarini", "anahtarinin",
    "oge", "ogeler", "ogeleri",
    "diger", "oteki", "baska", "kalan", "geri",
    "bu", "su", "o", "bunu", "sunu", "onu", "bunlar", "sunlar", "onlar", "bunlari", "onlari",
    "hepsi", "hepsini", "tumu", "tumunu", "butun", "her", "sey", "seyi",
})

# Yalnızca hedef tarafında soyulan kılıf sözcükleri ve kısa düz Türkçe durum ekleri.
_WRAPPER_SUFFIXES: tuple[str, ...] = (
    " kutusunun", " kutusunu", " kutusu",
    " anahtarının", " anahtarını", " anahtarı",
)
_CASE_SUFFIXES: tuple[str, ...] = (
    "leri", "ları", "nin", "nın", "nun", "nün",
    "yi", "yı", "yu", "yü", "ni", "nı", "nu", "nü",
    "i", "ı", "u", "ü",
)


@dataclass(frozen=True)
class ToggleIntent:
    """Kullanıcı hedefinden çıkarılan tekil bir onay kutusu / anahtar niyeti."""

    target: str
    polarity: TogglePolarity


def _tr_lower(text: str) -> str:
    """Türkçe büyük/küçük harf dönüşümünü (`İ->i`, `I->ı`, NFD `I\\u0307->i`) kararlı uygular."""
    return (
        text.replace("I\u0307", "i")
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
        .replace("\u0307", "")
        .replace("’", "'")
    )


def _fold_lower(lowered: str) -> str:
    return lowered.translate(_FOLD_TRANS)


_WRAPPERS_FOLDED = tuple(_fold_lower(w) for w in _WRAPPER_SUFFIXES)
_SUFFIXES_FOLDED = tuple(_fold_lower(s) for s in _CASE_SUFFIXES)


def _normalize_candidate(text: str) -> str:
    """UIA aday adını Türkçe uyumlu küçültür; aday tarafından hiç ek soymaz."""
    return " ".join(_tr_lower(text).split())


def _normalize_target(text: str) -> str:
    """Hedef adını Türkçe uyumlu küçültür ve sondaki kesme ekini (`Wi-Fi'yi` -> `wi-fi`) soyar."""
    return _APOSTROPHE_SUFFIX_RE.sub("", _normalize_candidate(text))


def _suffix_stripped(norm: str, *, folded: bool) -> set[str]:
    """Hedef ifadesinden tek bir kılıf sözcüğü veya düz durum eki soyulmuş adayları üretir."""
    wrappers = _WRAPPERS_FOLDED if folded else _WRAPPER_SUFFIXES
    suffixes = _SUFFIXES_FOLDED if folded else _CASE_SUFFIXES
    out = {
        norm[: -len(w)].strip()
        for w in wrappers
        if norm.endswith(w) and len(norm) - len(w) >= 2
    }
    last_word = norm.rsplit(" ", 1)[-1]
    for suffix in suffixes:
        if norm.endswith(suffix) and len(last_word) - len(suffix) >= 2:
            out.add(norm[: -len(suffix)])
    return out


def _has_forbidden_target_tokens(folded_words: Sequence[str]) -> bool:
    """Hedef sözcüklerinde bağlaç, olumsuzluk, koşul eki veya fiil varsa True döner."""
    for idx, word in enumerate(folded_words):
        if word in _CONNECTOR_WORDS or word in _NEGATION_WORDS:
            return True
        if word == "ya" and idx + 1 < len(folded_words) and folded_words[idx + 1] == "da":
            return True
        plain = word.replace("'", "")
        if _CONDITIONAL_WORD_RE.match(plain):
            return True
        stem = word.split("'", 1)[0]
        if _TARGET_VERB_RE.match(word) or _TARGET_VERB_RE.match(stem):
            return True
    return False


_EN_TOGGLE = re.compile(
    r"^(?:please )?(?:(?:(?:turn|switch) (?P<a>on|off)|(?P<verb>enable|disable)) (?P<t1>.+?)|"
    r"(?:turn|switch) (?P<t2>.+?) (?P<b>on|off))(?: please)?[.!]?$"
)
_EN_NOT_TARGET = frozenset(
    {"it", "this", "that", "them", "these", "those", "and", "or", "then", "not", "all",
     "everything", "up", "down", "computer", "pc"}
)


def _english_toggle(goal: str) -> tuple[ToggleIntent, ...]:
    found = _EN_TOGGLE.match(" ".join(goal.lower().split()))
    if found is None:
        return ()
    target = re.sub(r"^(?:the|my) | (?:setting|toggle|switch|checkbox)$", "",
                    found["t1"] or found["t2"])
    words = target.split()
    if not 1 <= len(words) <= 4 or _EN_NOT_TARGET.intersection(words) or "," in target:
        return ()
    state = found["a"] or found["b"] or found["verb"]
    return (ToggleIntent(target=target, polarity="on" if state in ("on", "enable") else "off"),)


def parse_toggle_intents(goal: str) -> tuple[ToggleIntent, ...]:
    """Yalnızca yalın `<hedef> <fiil>` kalıbına uyan tekil onay kutusu niyetini çıkarır.

    Baştaki/sondaki "lütfen" ile sondaki tek `.`/`!` temizlendikten sonra tüm hedef tam
    olarak 1-4 sözcüklük bir ad ve izinli bir aç/kapa fiilinden oluşmuyorsa `()` döner.
    """
    if not goal or "\n" in goal or "\r" in goal:
        return ()
    if english := _english_toggle(goal):
        return english
    text = " ".join(_tr_lower(goal).split())
    if not text:
        return ()
    if text[-1] in ".!":
        text = text[:-1].strip()
    if not text:
        return ()

    folded = _fold_lower(text)
    if folded.startswith("lutfen "):
        text = text[len("lutfen ") :].strip()
        folded = _fold_lower(text)
    if folded.endswith(" lutfen"):
        text = text[: -len(" lutfen")].strip()
        folded = _fold_lower(text)
    if not text:
        return ()

    match = _TRAILING_VERB_RE.search(folded)
    if match is None:
        return ()

    raw_target = text[: match.start()].strip()
    words = raw_target.split()
    if not 1 <= len(words) <= 4:
        return ()
    if any(not _PLAIN_WORD_RE.match(word) for word in words[:-1]):
        return ()
    last = words[-1]
    if not _LAST_WORD_RE.match(last):
        return ()
    if "'" in last and len(last.split("'", 1)[0]) < 2:
        return ()

    folded_words = [_fold_lower(w) for w in words]
    if _has_forbidden_target_tokens(folded_words):
        return ()

    segment = raw_target
    folded_seg = _fold_lower(segment)
    had_wrapper = False
    for wrapper in _WRAPPERS_FOLDED:
        if folded_seg.endswith(wrapper):
            segment = segment[: -len(wrapper)].strip()
            had_wrapper = True
            break

    segment = _APOSTROPHE_SUFFIX_RE.sub("", segment).strip()
    if not segment:
        return ()

    clean_folded_words = _fold_lower(segment).split()
    if not clean_folded_words or all(w in _GENERIC_STOPWORDS for w in clean_folded_words):
        return ()

    verb_folded = " ".join(match.group(0).split())
    if (
        not had_wrapper
        and _GENERIC_VERB_RE.match(verb_folded)
        and any(clean_folded_words[-1].startswith(p) for p in _NON_TOGGLE_HEAD_PREFIXES)
    ):
        return ()

    polarity: TogglePolarity = "off" if match.group("off") is not None else "on"
    return (ToggleIntent(target=segment, polarity=polarity),)


def _match_in_space(
    target_norm: str, candidates: Sequence[tuple[str, str]], *, folded: bool
) -> tuple[str | None, bool]:
    target_stripped = _suffix_stripped(target_norm, folded=folded)
    hits = [
        original
        for original, cand_norm in candidates
        if target_norm == cand_norm or cand_norm in target_stripped
    ]
    return (hits[0], False) if len(hits) == 1 else (None, len(hits) > 1)


def match_toggle_name(target: str, toggle_names: Sequence[str]) -> str | None:
    """Hedef öğe adını UIA onay kutusu/anahtar adlarıyla belirsizliğe düşmeden eşleştirir.

    Ek soyma yalnızca hedef tarafında yapılır; UIA aday adından asla ek soyulmaz. Önce
    Türkçe harfleri koruyan (`İ->i`, `I->ı`) karşılaştırma, eşleşme yoksa ASCII katlamalı
    yedek denenir. Tam olarak bir öğe eşleşmezse `None` döner.
    """
    if not target or not toggle_names:
        return None
    target_norm = _normalize_target(target)
    if not target_norm:
        return None

    lower_candidates = [(name, _normalize_candidate(name)) for name in toggle_names if name]
    matched, ambiguous = _match_in_space(target_norm, lower_candidates, folded=False)
    if matched is not None or ambiguous:
        return matched

    folded_candidates = [(name, _fold_lower(norm)) for name, norm in lower_candidates]
    return _match_in_space(_fold_lower(target_norm), folded_candidates, folded=True)[0]


def check_toggle_rules(
    goal: str,
    toggles: Mapping[str, str],
) -> tuple[bool | None, str]:
    """Hedefteki tekil onay kutusu/anahtar niyetini doğrulama anındaki UIA durumuyla karşılaştırır.

    Yalnızca doğrulama anında gözlemlenen öğelerdeki (`toggles`) tekil eşleşmeye bakar ve son
    durum tam olarak `"işaretli"` veya `"işaretsiz"` ise veto eder; aksi durumda `None` döner.
    """
    if not toggles:
        return None, ""
    intents = parse_toggle_intents(goal)
    if len(intents) != 1:
        return None, ""

    intent = intents[0]
    matched = match_toggle_name(intent.target, list(toggles.keys()))
    if matched is None:
        return None, ""

    state = toggles.get(matched)
    if state not in _KNOWN_TOGGLE_STATES:
        return None, ""

    expected = "işaretli" if intent.polarity == "on" else "işaretsiz"
    if state != expected:
        safe_name = mask_screen_secrets(matched)
        label = "açık" if intent.polarity == "on" else "kapalı"
        return (
            False,
            f'çelişki: "{safe_name}" {label} ({expected}) olmalıydı ama UIA durumu "{state}"',
        )
    return True, "onay kutusu durumu doğrulandı"
