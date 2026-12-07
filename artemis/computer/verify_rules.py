"""Bilgisayar kullanımı doğrulaması için muhafazakâr, saf kural tabanlı veto.

Ekran görüntüsü almaz, model çağırmaz ve modül içe aktarımında Windows bağımlılığı taşımaz.
Yalnızca oturumda zaten gözlemlenen UIA onay kutusu/anahtar durumlarını kullanıcının
hedefindeki açık niyetlerle karşılaştırır. Birleşik karar yalnız veto eder; kanıt eksik,
belirsiz veya şüpheli ise görüş bildirmez (`None`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from artemis.computer.actions import mask_screen_secrets

TogglePolarity = Literal["on", "off", "unchanged"]

_KNOWN_TOGGLE_STATES: frozenset[str] = frozenset({"işaretli", "işaretsiz"})
_FOLD_TRANS = str.maketrans({"ı": "i", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})

_WORD_RE = re.compile(r"[a-zçğıöşü0-9]+(?:-[a-zçğıöşü0-9]+)*")
_CLAUSE_SPLIT_RE = re.compile(
    r"[;\n!?,]+|\.(?=\s|$)|\s+(?:(?:daha\s+sonra|ard[ıi]ndan|sonra|ve|ama|ancak|fakat)\s+)+"
)
_REPEAT_WORD_RE = re.compile(r"\b(?:tekrar|yeniden)\b")

# Folded ASCII üzerinde aç/kapa/dokunma fiilleri; negatif ekler (-ma/-me) dışlanır.
_TOGGLE_VERB_RE = re.compile(
    r"(?:"
    r"(?P<off>"
    r"\bdevre\s+disi\s+(?:birak(?:in|iniz|ip|arak)?|yap(?:in|iniz)?)\b"
    r"|\bpasif(?:lestir(?:in|iniz)?|\s+(?:et|edin|yap|yapin))\b"
    r"|\b(?:isaretini|isareti|secimini|secimi|tikini|tiki)\s+"
    r"(?:kaldir(?:in|iniz|ip)?|temizle(?:yin|yiniz)?)\b"
    r"|\bkapali\s+(?:yap(?:in|iniz)?|hale\s+getir(?:in|iniz)?)\b"
    r"|\bisaretsiz\s+yap(?:in|iniz)?\b"
    r"|\bkapat(?:in|iniz|ip|arak|ir\s+misin(?:iz)?|abilir\s+misin(?:iz)?)?\b"
    r")|(?P<unchanged>"
    r"\bdokunma(?:yin|yiniz|dan)?\b|\bdegistirme(?:yin|yiniz|den)?\b"
    r"|\belleme(?:yin|yiniz|den)?\b|\boynama(?:yin|yiniz|dan)?\b"
    r"|\b(?:oldugu\s+gibi|aynen)\s+(?:birak(?:in|iniz)?|kalsin)\b"
    r")|(?P<on>"
    r"\betkinlestir(?:in|iniz|ip|erek)?\b"
    r"|\baktif(?:lestir(?:in|iniz)?|\s+(?:et|edin|yap|yapin))\b"
    r"|\bisaretle(?:yin|yiniz|yip|yerek)?\b"
    r"|\b(?:acik|secili|isaretli)\s+(?:yap(?:in|iniz)?|hale\s+getir(?:in|iniz)?)\b"
    r"|\bac(?:in|iniz|ip|arak|ar\s+misin(?:iz)?|abilir\s+misin(?:iz)?)?\b"
    r"|\bsec(?:in|iniz|ip|erek)?\b"
    r"))"
)
_GENERIC_VERB_RE = re.compile(
    r"^(?:ac|kapat|sec)(?:in|iniz|ip|arak|erek|(?:ar|ir|abilir)\s+misin(?:iz)?)?$"
)
_NON_TOGGLE_HEAD_PREFIXES = (
    "dosya", "klasor", "sekme", "sayfa", "pencere", "uygulama", "program",
    "bolum", "video", "baglanti", "link", "menu", "form", "belge", "tarayici", "site",
)
_LEADING_LOCATION_RE = re.compile(
    r"^.*?\b(?:sekmesinde|sayfasinda|penceresinde|ekraninda|menusunde|ayarlarinda|"
    r"kisminda|bolumunde|panelinde|bolmesinde|kutusunda|alaninda|sekmede|sayfada|"
    r"pencerede|ekranda|menude|ayarlarda|panelde|altinda|icinde|uzerinde)\s+"
)
_LEADING_CONJ_RE = re.compile(
    r"^(?:(?:ve|ama|ancak|fakat|yalniz|yalnizca|sadece|ayrica|sonra|ardindan|"
    r"daha\s+sonra|lutfen|simdi|ise|de|da)\s+)+"
)
_TRAILING_CONJ_RE = re.compile(r"\b(?:ve|veya|ya\s+da|sonra|ama|ancak|fakat)$")

_GENERIC_STOPWORDS = frozenset({
    "ayar", "ayari", "ayarlar", "ayarlari", "ayarlara", "ayarlarina",
    "secenek", "secenegi", "secenekler", "secenekleri", "seceneklere",
    "kutu", "kutusu", "kutusunu", "kutusuna", "kutusunun", "kutular", "kutulari", "kutulara",
    "anahtar", "anahtari", "anahtarini", "anahtarina", "oge", "ogeler", "ogeleri", "ogelere",
    "diger", "oteki", "baska", "kalan", "geri", "bu", "su", "o", "bunu", "sunu", "onu",
    "buna", "suna", "ona", "bunlar", "sunlar", "onlar", "bunlari", "onlari", "bunlara",
    "onlara", "hepsi", "hepsini", "hepsine", "tumu", "tumunu", "tumune", "butun", "her",
    "sey", "seyi",
})

_DOUBLE_QUOTED_WRAP_RE = re.compile(r'["“”]([^"“”]+)["“”](?:\'?[a-zçğıöşü]+)?')
_SINGLE_QUOTED_WRAP_RE = re.compile(r"(?<!\w)'([^']+)'(?:[a-zçğıöşü]+)?")
_APOSTROPHE_SUFFIX_RE = re.compile(r"(?<=[a-zçğıöşü0-9]{2})'[a-zçğıöşü]+$")

# Yalın kılıf sözcükleri ve düz Türkçe durum ekleri (ünsüz sertleşmesi/yumuşaması yok).
_WRAPPER_SUFFIXES: tuple[str, ...] = (
    " kutusunun", " kutusunu", " kutusuna", " kutusu",
    " anahtarının", " anahtarını", " anahtarına", " anahtarı",
)
_CASE_SUFFIXES: tuple[str, ...] = (
    "leri", "ları", "lere", "lara", "nin", "nın", "nun", "nün",
    "yi", "yı", "yu", "yü", "ye", "ya", "ni", "nı", "nu", "nü", "ne", "na",
    "i", "ı", "u", "ü", "e", "a",
)


@dataclass(frozen=True)
class ToggleIntent:
    """Kullanıcı hedefinden çıkarılan tek bir onay kutusu / anahtar niyeti."""

    target: str
    polarity: TogglePolarity


def _tr_lower(text: str) -> str:
    """Türkçe büyük/küçük harf dönüşümünü (`İ->i`, `I->ı`) kararlı biçimde uygular."""
    return text.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "").replace("’", "'")


def _fold_lower(lowered: str) -> str:
    return lowered.translate(_FOLD_TRANS)


_WRAPPERS_FOLDED = tuple(_fold_lower(w) for w in _WRAPPER_SUFFIXES)
_SUFFIXES_FOLDED = tuple(_fold_lower(s) for s in _CASE_SUFFIXES)


def _normalize_name(text: str) -> str:
    """Öğe adını Türkçe uyumlu küçültür ve sondaki kesme ekini (`Wi-Fi'yi` -> `wi-fi`) soyar."""
    return _APOSTROPHE_SUFFIX_RE.sub("", " ".join(_tr_lower(text).split()))


def _suffix_stripped(norm: str, *, folded: bool) -> set[str]:
    """İfadeden tek bir kılıf sözcüğü veya düz durum eki soyulmuş adayları üretir."""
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


def _clean_toggle_target(raw_lowered: str, verb_folded: str) -> str | None:
    """Fiilden önceki ham metinden öğe adını ayıklar; geçersiz/belirsizse `None` döner."""
    unquoted = _SINGLE_QUOTED_WRAP_RE.sub(r"\1", _DOUBLE_QUOTED_WRAP_RE.sub(r"\1", raw_lowered))
    segment = " ".join(unquoted.split())
    if not segment:
        return None
    folded_seg = _fold_lower(segment)

    for pattern in (_LEADING_LOCATION_RE, _LEADING_CONJ_RE):
        match = pattern.match(folded_seg)
        if match:
            segment = segment[match.end() :].strip()
            folded_seg = _fold_lower(segment)
    if not segment or _TRAILING_CONJ_RE.search(folded_seg):
        return None

    had_wrapper = False
    for wrapper in _WRAPPERS_FOLDED:
        if folded_seg.endswith(wrapper):
            segment = segment[: -len(wrapper)].strip()
            had_wrapper = True
            break

    segment = _APOSTROPHE_SUFFIX_RE.sub("", segment).strip()
    if not segment:
        return None
    words_folded = _WORD_RE.findall(_fold_lower(segment))
    if not words_folded or all(word in _GENERIC_STOPWORDS for word in words_folded):
        return None
    if (
        not had_wrapper
        and _GENERIC_VERB_RE.match(verb_folded)
        and any(words_folded[-1].startswith(prefix) for prefix in _NON_TOGGLE_HEAD_PREFIXES)
    ):
        return None
    return segment


def parse_toggle_intents(goal: str) -> tuple[ToggleIntent, ...]:
    """Kullanıcı hedefindeki açık onay kutusu/anahtar niyetlerini muhafazakâr biçimde çıkarır.

    Hedefte "tekrar"/"yeniden" geçiyorsa, herhangi bir aç/kapa/dokunma fiili tekil bir hedef
    üretemiyorsa veya aynı hedef birden fazla niyet alıyorsa hiç görüş bildirmez (`()`).
    """
    if not goal or not goal.strip():
        return ()
    lowered_goal = _tr_lower(goal)
    folded_goal = _fold_lower(lowered_goal)
    if _REPEAT_WORD_RE.search(folded_goal):
        return ()

    total_verbs = sum(1 for _ in _TOGGLE_VERB_RE.finditer(folded_goal))
    if total_verbs == 0:
        return ()

    intents: list[ToggleIntent] = []
    for raw_clause in _CLAUSE_SPLIT_RE.split(lowered_goal):
        clause = raw_clause.strip()
        if not clause:
            continue
        cursor = 0
        for match in _TOGGLE_VERB_RE.finditer(_fold_lower(clause)):
            polarity: TogglePolarity = (
                "off" if match.group("off") is not None
                else "unchanged" if match.group("unchanged") is not None
                else "on"
            )
            target = _clean_toggle_target(
                clause[cursor : match.start()], " ".join(match.group(0).split())
            )
            cursor = match.end()
            if target is None:
                return ()
            intents.append(ToggleIntent(target=target, polarity=polarity))

    if len(intents) != total_verbs:
        return ()
    for idx, intent in enumerate(intents):
        if any(
            match_toggle_name(intent.target, [other.target]) is not None
            for other in intents[idx + 1 :]
        ):
            return ()
    return tuple(intents)


def _match_in_space(
    target_norm: str, candidates: Sequence[tuple[str, str]], *, folded: bool
) -> tuple[str | None, bool]:
    target_stripped = _suffix_stripped(target_norm, folded=folded)
    hits = [
        original
        for original, cand_norm in candidates
        if target_norm == cand_norm
        or cand_norm in target_stripped
        or target_norm in _suffix_stripped(cand_norm, folded=folded)
    ]
    return (hits[0], False) if len(hits) == 1 else (None, len(hits) > 1)


def match_toggle_name(target: str, toggle_names: Sequence[str]) -> str | None:
    """Hedef öğe adını UIA onay kutusu/anahtar adlarıyla belirsizliğe düşmeden eşleştirir.

    Önce Türkçe harfleri koruyan (`İ->i`, `I->ı`) karşılaştırma denenir; eşleşme yoksa
    ASCII katlamalı yedek aranır. Tam olarak bir öğe eşleşmezse `None` döner.
    """
    if not target or not toggle_names:
        return None
    target_norm = _normalize_name(target)
    if not target_norm:
        return None

    lower_candidates = [(name, _normalize_name(name)) for name in toggle_names if name]
    matched, ambiguous = _match_in_space(target_norm, lower_candidates, folded=False)
    if matched is not None or ambiguous:
        return matched

    folded_candidates = [(name, _fold_lower(norm)) for name, norm in lower_candidates]
    return _match_in_space(_fold_lower(target_norm), folded_candidates, folded=True)[0]


def check_toggle_rules(
    goal: str,
    toggles_first: Mapping[str, str],
    toggles_last: Mapping[str, str],
) -> tuple[bool | None, str]:
    """Hedefteki açık onay kutusu/anahtar niyetlerini UIA durumlarıyla karşılaştırır.

    Yalnızca son UIA durumu tam olarak `"işaretli"` veya `"işaretsiz"` ise veto eder;
    `"belirsiz"`, `"ara"` veya bilinmeyen durumlarda görüş bildirmez (`None`).
    """
    if not toggles_last:
        return None, ""
    intents = parse_toggle_intents(goal)
    if not intents:
        return None, ""

    toggle_names = list(dict.fromkeys([*toggles_first.keys(), *toggles_last.keys()]))
    resolved: dict[str, TogglePolarity] = {}
    for intent in intents:
        matched = match_toggle_name(intent.target, toggle_names)
        if matched is None:
            continue
        if matched in resolved:
            return None, ""
        resolved[matched] = intent.polarity

    contradictions: list[str] = []
    confirmed = 0
    for name, polarity in resolved.items():
        last_state = toggles_last.get(name)
        if last_state not in _KNOWN_TOGGLE_STATES:
            continue
        safe_name = mask_screen_secrets(name)
        if polarity in ("on", "off"):
            expected = "işaretli" if polarity == "on" else "işaretsiz"
            label = "açık" if polarity == "on" else "kapalı"
            if last_state != expected:
                contradictions.append(
                    f'çelişki: "{safe_name}" {label} ({expected}) olmalıydı ama '
                    f'UIA durumu "{last_state}"'
                )
            else:
                confirmed += 1
        else:
            first_state = toggles_first.get(name)
            if first_state not in _KNOWN_TOGGLE_STATES:
                continue
            if first_state != last_state:
                contradictions.append(
                    f'çelişki: "{safe_name}" değişmemeliydi ama durumu değişti '
                    f"({first_state} → {last_state})"
                )
            else:
                confirmed += 1

    if contradictions:
        return False, "; ".join(contradictions)
    return (True, "onay kutusu durumu doğrulandı") if confirmed else (None, "")
