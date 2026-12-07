"""Bilgisayar kullanımı doğrulaması için deterministik, saf kural tabanlı vetolar.

Ekran görüntüsü almaz, model çağırmaz ve modül içe aktarımında Windows bağımlılığı taşımaz.
Yalnızca oturumda zaten gözlemlenen UIA olgularını (onay kutusu/anahtar durumları ve
görünür alan değerleri) kullanıcının hedefindeki açık niyetlerle karşılaştırır.

Birleşik karar yalnız veto eder: başarısız doğrulamayı asla başarıya çevirmez; kanıt eksik
veya belirsizse görüş bildirmez (`None`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from artemis.computer.actions import mask_screen_secrets

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement

TogglePolarity = Literal["on", "off", "unchanged"]

_FOLD_TRANS = str.maketrans({"ı": "i", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})

# Türkçe harf uyumlu belirteç: iç tire (wi-fi, e-posta) korunur.
_WORD_RE = re.compile(r"[a-zçğıöşü0-9]+(?:-[a-zçğıöşü0-9]+)*")
_CLAUSE_SPLIT_RE = re.compile(r"[;\n!?,]+|\.(?=\s|$)")

# Kural ayrıştırıcıda (folded ASCII üzerinde) aç/kapa/değiştirme fiilleri.
# Negatif ekler (açma, kapatma, işaretleme, seçme, etkinleştirme) eşleşmeyecek biçimde
# yalnızca olumlu/istenen kipler tam sözcük sınırıyla eşleştirilir.
_TOGGLE_VERB_RE = re.compile(
    r"(?:"
    r"(?P<off>"
    r"\bdevre\s+disi\s+(?:birak(?:in|iniz|ip|arak)?|yap(?:in|iniz)?)\b"
    r"|\bpasif(?:lestir(?:in|iniz)?|\s+(?:et|edin|yap|yapin))\b"
    r"|\b(?:isaretini|isareti|secimini|secimi|tikini|tiki)\s+(?:kaldir(?:in|iniz|ip)?|temizle(?:yin|yiniz)?)\b"
    r"|\bkapali\s+(?:yap(?:in|iniz)?|hale\s+getir(?:in|iniz)?)\b"
    r"|\bisaretsiz\s+yap(?:in|iniz)?\b"
    r"|\bkapat(?:in|iniz|ip|arak|ir\s+misin(?:iz)?|abilir\s+misin(?:iz)?)?\b"
    r")"
    r"|(?P<unchanged>"
    r"\bdokunma(?:yin|yiniz|dan)?\b"
    r"|\bdegistirme(?:yin|yiniz|den)?\b"
    r"|\belleme(?:yin|yiniz|den)?\b"
    r"|\boynama(?:yin|yiniz|dan)?\b"
    r"|\boldugu\s+gibi\s+(?:birak(?:in|iniz)?|kalsin)\b"
    r"|\baynen\s+(?:birak(?:in|iniz)?|kalsin)\b"
    r")"
    r"|(?P<on>"
    r"\betkinlestir(?:in|iniz|ip|erek)?\b"
    r"|\baktif(?:lestir(?:in|iniz)?|\s+(?:et|edin|yap|yapin))\b"
    r"|\bisaretle(?:yin|yiniz|yip|yerek)?\b"
    r"|\b(?:acik|secili|isaretli)\s+(?:yap(?:in|iniz)?|hale\s+getir(?:in|iniz)?)\b"
    r"|\bac(?:in|iniz|ip|arak|ar\s+misin(?:iz)?|abilir\s+misin(?:iz)?)?\b"
    r"|\bsec(?:in|iniz|ip|erek)?\b"
    r")"
    r")"
)

# Yalnızca genel aç/kapa/seç fiilleriyle gelince onay kutusu niyeti sayılmayan nesneler.
_GENERIC_TOGGLE_VERBS = frozenset(
    {
        "ac", "acin", "aciniz", "acip", "acarak",
        "kapat", "kapatin", "kapatiniz", "kapatip", "kapatarak",
        "sec", "secin", "seciniz", "secip", "secerek",
    }
)
_NON_TOGGLE_HEAD_PREFIXES = (
    "dosya",
    "klasor",
    "sekme",
    "sayfa",
    "pencere",
    "uygulama",
    "program",
    "bolum",
    "video",
    "baglanti",
    "link",
    "menu",
    "form",
    "belge",
    "tarayici",
    "site",
)

# Öğe adından önce gelebilen yer/konum bağlamı (yalnızca UI kapsayıcı yer adları).
_LEADING_LOCATION_RE = re.compile(
    r"^.*?\b(?:"
    r"sekmesinde|sayfasinda|penceresinde|ekraninda|menusunde|ayarlarinda|"
    r"kisminda|bolumunde|panelinde|bolmesinde|kutusunda|alaninda|"
    r"sekmede|sayfada|pencerede|ekranda|menude|ayarlarda|panelde|"
    r"altinda|icinde|uzerinde"
    r")\s+"
)

# Bir önceki eylem fiilinden sonra gelen "ve" bağlacını hedef adından ayırır;
# "Ses ve görüntüyü aç" gibi ad içi "ve" bağlacına dokunmaz.
_PREV_ACTION_CONJ_RE = re.compile(
    r"^.*?\b(?:"
    r"git|gec|tikla|bas|kaydet|uygula|bekle|yaz|gir|oku|bul|doldur|gonder|"
    r"ac|kapat|sec|isaretle|etkinlestir|kaldir|birak|dokunma|degistirme|elleme"
    r")\w*\s+ve\s+"
)

_LEADING_CONJ_RE = re.compile(
    r"^(?:(?:ve|ama|ancak|fakat|yalniz|yalnizca|sadece|ayrica|sonra|ardindan|"
    r"daha\s+sonra|lutfen|simdi|ise|de|da)\s+)+"
)

_TRAILING_CONJ_RE = re.compile(r"\b(?:ve|veya|ya\s+da|sonra|ama|ancak|fakat)$")

# Tekil kapsayıcı sözcükler hedef adının sonundan kırpılır
# ("Bildirimler kutusunu" -> "Bildirimler").
_TRAILING_TOGGLE_WRAPPER_RE = re.compile(
    r"\s+(?:"
    r"onay\s+kutusu(?:nu|ni|na|ne|nun|nin|n)?|"
    r"kutucu(?:gu|gunu|guna|gunun)|"
    r"kutusu(?:nu|ni|na|ne|nun|nin|n)?|"
    r"secene(?:gi|gini|gine|ginin)|"
    r"anahtar(?:i|ini|ina|inin)?|"
    r"dugme(?:si|sini|sine|sinin)?|"
    r"buton(?:u|unu|una|unun)?|"
    r"salter(?:i|ini|ine|inin)?|"
    r"ayar(?:i|ini|ina|inin)|"
    r"checkbox(?:'?[a-z]+)?|"
    r"switch(?:'?[a-z]+)?|"
    r"toggle(?:'?[a-z]+)?"
    r")$"
)

# Tek başına bir öğeyi adlandırmayan genel sözcükler.
_GENERIC_STOPWORDS: frozenset[str] = frozenset(
    {
        "ayar", "ayari", "ayarlar", "ayarlari", "ayarlara", "ayarlarina",
        "secenek", "secenegi", "secenekler", "secenekleri", "seceneklere",
        "kutu", "kutusu", "kutular", "kutulari", "kutulara",
        "oge", "ogeler", "ogeleri", "ogelere",
        "diger", "oteki", "baska", "kalan", "geri",
        "bu", "su", "o", "bunu", "sunu", "onu", "buna", "suna", "ona",
        "bunlar", "sunlar", "onlar", "bunlari", "onlari", "bunlara", "onlara",
        "hepsi", "hepsini", "hepsine", "tumu", "tumunu", "tumune", "butun", "her", "sey", "seyi",
    }
)

# Tırnak içine alınmış hedef metinleri (çift tırnak, eğik tırnak veya tek tırnak).
_DOUBLE_QUOTED_WRAP_RE = re.compile(r'["“”]([^"“”]+)["“”](?:[\'’]?[A-Za-zÇĞİÖŞÜçğıöşü]+)?')
_SINGLE_QUOTED_WRAP_RE = re.compile(r"(?<!\w)'([^']+)'(?:[A-Za-zÇĞİÖŞÜçğıöşü]+)?")
_FIELD_BOUNDARY_RE = re.compile(r"[;\n!?,]+|\.(?=\s|$)")

# Alan değeri kuralı: açık tırnak içi metin + yazma fiili.
_QUOTED_LITERAL_RE = re.compile(
    r'"([^"\r\n]+)"|“([^”\r\n]+)”|(?<!\w)\'([^\'\r\n]+)\'(?!\w)'
)
_FIELD_NOUN_RE = re.compile(
    r"\s+(?:"
    r"alan(?:i|ini|ina|inda|in)?|"
    r"kutu(?:su|sunu|suna|sunda|sunun)?|"
    r"kutucu(?:gu|gunu|guna|gunda)?|"
    r"yer(?:i|ini|ine)?|"
    r"kism(?:i|ini|ina)?|"
    r"bolum(?:u|unu|une)?|"
    r"cubu(?:gu|gunu|guna)?|"
    r"bolme(?:si|sini|sine)?|"
    r"giris(?:i|ini|ine)?"
    r")$"
)
_FIELD_PREFIX_CONTEXT_RE = re.compile(
    r"^(?:(?:formdaki|sayfadaki|penceredeki|ekrandaki|profildeki|diyalogdaki|"
    r"buradaki|ilgili|acik|mevcut)\s+)+"
)
_WRITE_VERB_DIRECT_RE = re.compile(
    r"^(?:"
    r"yaz(?:in|iniz|ip|arak|ar\s+misin(?:iz)?|abilir\s+misin(?:iz)?)?|"
    r"gir(?:in|iniz|ip|erek|er\s+misin(?:iz)?|ebilir\s+misin(?:iz)?)?|"
    r"doldur(?:un|unuz|up)?|"
    r"olarak\s+(?:degistir(?:in|iniz)?|guncelle(?:yin|yiniz)?|ayarla(?:yin|yiniz)?|"
    r"yaz(?:in|iniz)?|gir(?:in|iniz)?)"
    r")\b"
)
_WRITE_VERB_WITH_FIELD_RE = re.compile(r"^yap(?:in|iniz)?\b")
_ALT_ORDER_FIELD_RE = re.compile(
    r"^(?:(?:metnini|degerini|ifadesini|yazisini|bilgisini)\s+)?"
    r"(?P<field>.+?)\s+"
    r"(?:alan(?:i|ini|ina|inda)?|kutu(?:su|sunu|suna|sunda)?|kutucu(?:gu|gunu|guna)?|"
    r"yer(?:i|ini|ine)?|kism(?:i|ini|ina)?|cubu(?:gu|gunu|guna)?)\s+"
    r"(?:yaz(?:in|iniz|ip)?|gir(?:in|iniz|ip)?|doldur(?:un|unuz)?)\b"
)

# Türkçe durum/iyelik ekleri (uzundan kısaya) ve ünsüz yumuşaması geri dönüşü.
_CASE_SUFFIXES_3 = ("nın", "nin", "nun", "nün", "yın", "yin", "yun", "yün")
_CASE_SUFFIXES_2 = (
    "yı", "yi", "yu", "yü", "ya", "ye",
    "nı", "ni", "nu", "nü", "na", "ne",
    "ın", "in", "un", "ün",
)
_CASE_SUFFIXES_1 = ("ı", "i", "u", "ü", "a", "e")
_HARDEN_MAP: dict[str, tuple[str, ...]] = {
    "ğ": ("k", "g"),
    "b": ("p",),
    "d": ("t",),
    "c": ("ç",),
}
_HARDEN_MAP_FOLDED: dict[str, tuple[str, ...]] = {
    "g": ("k",),
    "b": ("p",),
    "d": ("t",),
    "c": ("c",),
}


@dataclass(frozen=True)
class ToggleIntent:
    """Kullanıcı hedefinden çıkarılan tek bir onay kutusu / anahtar niyeti."""

    target: str
    polarity: TogglePolarity


@dataclass(frozen=True)
class FieldValueIntent:
    """Kullanıcı hedefinden çıkarılan tırnak içi alan değeri yazma niyeti."""

    field_name: str | None
    expected_value: str


def _tr_lower(text: str) -> str:
    """Türkçe büyük/küçük harf dönüşümünü (`İ->i`, `I->ı`) kararlı biçimde uygular."""
    return (
        text.replace("İ", "i")
        .replace("I", "ı")
        .lower()
        .replace("\u0307", "")
        .replace("’", "'")
    )


def _fold_lower(lowered: str) -> str:
    """`_tr_lower` çıktısını 1-1 karakter uzunluğunu koruyarak ASCII'ye indirger."""
    return lowered.translate(_FOLD_TRANS)


def _fold(text: str) -> str:
    """Türkçe aksan/noktalı harfleri ASCII karşılıklarına indirgeyip küçültür."""
    return _fold_lower(_tr_lower(text))


def _collapse_spaces(text: str) -> str:
    return " ".join(text.split())


def _unwrap_quotes(text: str) -> str:
    cleaned = _DOUBLE_QUOTED_WRAP_RE.sub(r"\1", text)
    return _SINGLE_QUOTED_WRAP_RE.sub(r"\1", cleaned)


def _clean_toggle_target(raw_lowered: str, verb_folded: str) -> str | None:
    """Fiilden önceki ham metinden öğe adını ayıklar; geçersiz/belirsizse `None` döner."""
    segment = _collapse_spaces(_unwrap_quotes(raw_lowered))
    if not segment:
        return None
    folded_seg = _fold_lower(segment)

    # Önce varsa önceki eylem + "ve" bağlacını, sonra UI kapsayıcı yer önekini kırp.
    for pattern in (_PREV_ACTION_CONJ_RE, _LEADING_LOCATION_RE, _LEADING_CONJ_RE):
        match = pattern.match(folded_seg)
        if match:
            segment = segment[match.end() :].strip()
            folded_seg = _fold_lower(segment)
    # Yer önekinden sonra kalan başta "ve/lütfen" gibi dolgu sözcüklerini tekrar temizle.
    lead = _LEADING_CONJ_RE.match(folded_seg)
    if lead:
        segment = segment[lead.end() :].strip()
        folded_seg = _fold_lower(segment)

    if not segment or _TRAILING_CONJ_RE.search(folded_seg):
        return None

    # Tekil kapsayıcı sözcüklerini ("kutusunu", "seçeneğini", "ayarını") sondan kırp.
    wrapper = _TRAILING_TOGGLE_WRAPPER_RE.search(folded_seg)
    had_toggle_wrapper = wrapper is not None
    if wrapper is not None:
        segment = segment[: wrapper.start()].strip()
        folded_seg = _fold_lower(segment)

    if not segment:
        return None

    words_folded = _WORD_RE.findall(folded_seg)
    if not words_folded:
        return None
    if all(word in _GENERIC_STOPWORDS for word in words_folded):
        return None

    # Genel aç/kapa/seç fiillerinde dosya/sekme/pencere/bölüm gibi nesneleri ele.
    if not had_toggle_wrapper and verb_folded in _GENERIC_TOGGLE_VERBS:
        last_word = words_folded[-1]
        if any(last_word.startswith(prefix) for prefix in _NON_TOGGLE_HEAD_PREFIXES):
            return None

    return segment


def parse_toggle_intents(goal: str) -> tuple[ToggleIntent, ...]:
    """Kullanıcı hedefindeki açık onay kutusu/anahtar niyetlerini çıkarır.

    Örnekler:
    - "Karanlık temayı aç" -> `(ToggleIntent("karanlık temayı", "on"),)`
    - "E-posta bildirimlerini kapat; anlık bildirimlere dokunma" -> iki niyet.
    - "Dosyayı aç" veya niyetsiz hedef -> `()`.
    """
    if not goal or not goal.strip():
        return ()
    intents: list[ToggleIntent] = []
    for raw_clause in _CLAUSE_SPLIT_RE.split(goal):
        lowered = _tr_lower(raw_clause)
        folded = _fold_lower(lowered)
        cursor = 0
        for match in _TOGGLE_VERB_RE.finditer(folded):
            polarity: TogglePolarity
            if match.group("off") is not None:
                polarity = "off"
            elif match.group("unchanged") is not None:
                polarity = "unchanged"
            else:
                polarity = "on"
            preceding = lowered[cursor : match.start()]
            cursor = match.end()
            verb_folded = _collapse_spaces(match.group(0))
            target = _clean_toggle_target(preceding, verb_folded)
            if target is not None:
                intents.append(ToggleIntent(target=target, polarity=polarity))
    return tuple(intents)


def _token_stem_variants(token: str, *, folded: bool) -> set[str]:
    """Tek bir Türkçe sözcüğün kesme/durum eki soyulmuş olası kök biçimlerini üretir."""
    variants: set[str] = {token}
    if "'" in token:
        base = token.rsplit("'", 1)[0].strip()
        if len(base) >= 2:
            variants.add(base)
        return variants

    suffixes_3 = tuple(_fold_lower(s) for s in _CASE_SUFFIXES_3) if folded else _CASE_SUFFIXES_3
    suffixes_2 = tuple(_fold_lower(s) for s in _CASE_SUFFIXES_2) if folded else _CASE_SUFFIXES_2
    suffixes_1 = tuple(_fold_lower(s) for s in _CASE_SUFFIXES_1) if folded else _CASE_SUFFIXES_1
    harden = _HARDEN_MAP_FOLDED if folded else _HARDEN_MAP

    for suffix in suffixes_3:
        if token.endswith(suffix) and len(token) - len(suffix) >= 2:
            variants.add(token[: -len(suffix)])
    for suffix in suffixes_2:
        if token.endswith(suffix) and len(token) - len(suffix) >= 2:
            stem = token[: -len(suffix)]
            variants.add(stem)
            if suffix in ("ın", "in", "un", "ün") and stem[-1] in harden:
                for hard in harden[stem[-1]]:
                    variants.add(stem[:-1] + hard)
    for suffix in suffixes_1:
        if token.endswith(suffix) and len(token) - len(suffix) >= 2:
            stem = token[: -len(suffix)]
            variants.add(stem)
            if stem[-1] in harden:
                for hard in harden[stem[-1]]:
                    variants.add(stem[:-1] + hard)
    return variants


def _phrase_variants(phrase: str, *, folded: bool) -> set[str]:
    """İfadenin son sözcüğüne Türkçe çekim eki soyma uygulayarak aday biçimler üretir."""
    normalized = _collapse_spaces(phrase)
    if not normalized:
        return set()
    parts = normalized.split(" ")
    prefix = " ".join(parts[:-1])
    last_variants = _token_stem_variants(parts[-1], folded=folded)
    if not prefix:
        return last_variants
    return {f"{prefix} {variant}" for variant in last_variants}


def _phrase_tokens(text: str) -> tuple[str, ...]:
    """İfadeyi kesme işareti korunarak karşılaştırma belirteçlerine böler."""
    return tuple(
        token
        for token in re.findall(r"[a-zçğıöşü0-9]+(?:-[a-zçğıöşü0-9]+)*(?:'[a-zçğıöşü]+)?", text)
        if token
    )


def _match_in_space(
    target_norm: str,
    candidates: Sequence[tuple[str, str]],
    *,
    folded: bool,
) -> tuple[str | None, bool]:
    """Tek normalize uzayda eşleşme arar; `(eşleşen_ad, belirsiz_mi)` döner."""
    target_variants = _phrase_variants(target_norm, folded=folded)

    # 1. Katman: tam ad eşleşmesi (çekim eki soyulmuş adaylarla).
    exact = [
        original
        for original, norm in candidates
        if norm in target_variants or bool(_phrase_variants(norm, folded=folded) & target_variants)
    ]
    if len(exact) == 1:
        return exact[0], False
    if len(exact) > 1:
        return None, True

    # 2. Katman: tüm hedef belirteçlerinin aday adının belirteç kümesinde yer alması.
    target_tokens = _phrase_tokens(target_norm)
    if not target_tokens:
        return None, False
    # Tek karakterlik veya yalnız genel durdurma sözcükleriyle kısmi eşleşme yapılmaz.
    if len(target_tokens) == 1 and (
        len(target_tokens[0].split("'", 1)[0]) < 3
        or _fold_lower(target_tokens[0].split("'", 1)[0]) in _GENERIC_STOPWORDS
    ):
        return None, False

    subset_hits: list[str] = []
    for original, norm in candidates:
        cand_tokens = _phrase_tokens(norm)
        cand_expanded: set[str] = set()
        for tok in cand_tokens:
            cand_expanded |= _token_stem_variants(tok, folded=folded)
        if all(
            bool(_token_stem_variants(tok, folded=folded) & cand_expanded)
            for tok in target_tokens
        ):
            subset_hits.append(original)
    if len(subset_hits) == 1:
        return subset_hits[0], False
    if len(subset_hits) > 1:
        return None, True
    return None, False


def match_toggle_name(target: str, toggle_names: Sequence[str]) -> str | None:
    """Hedef öğe adını UIA onay kutusu/anahtar adlarıyla belirsizliğe düşmeden eşleştirir.

    Önce Türkçe harfleri koruyan (`İ->i`, `I->ı`) karşılaştırma denenir; eşleşme yoksa
    ASCII katlamalı (`ı->i`, `ş->s` vb.) yedek aranır. Birden çok öğe eşleşirse `None` döner.
    """
    if not target or not toggle_names:
        return None
    target_lower = _collapse_spaces(_tr_lower(target))
    if not target_lower:
        return None

    lower_candidates = [(name, _collapse_spaces(_tr_lower(name))) for name in toggle_names if name]
    matched, ambiguous = _match_in_space(target_lower, lower_candidates, folded=False)
    if matched is not None or ambiguous:
        return matched

    folded_target = _fold_lower(target_lower)
    folded_candidates = [(name, _fold_lower(norm)) for name, norm in lower_candidates]
    matched_folded, _ = _match_in_space(folded_target, folded_candidates, folded=True)
    return matched_folded


def check_toggle_rules(
    goal: str,
    toggles_first: Mapping[str, str],
    toggles_last: Mapping[str, str],
) -> tuple[bool | None, str]:
    """Hedefteki açık onay kutusu/anahtar niyetlerini UIA durumlarıyla karşılaştırır.

    Dönüş:
    - `(False, kanıt)`: kesin çelişki (veto).
    - `(True, kanıt)`: eşleşen tüm niyetler UIA durumuyla uyumlu (başarısız modeli kurtarmaz).
    - `(None, "")`: açık niyet, UIA verisi veya tekil eşleşme yok (görüş yok).
    """
    if not toggles_last:
        return None, ""
    intents = parse_toggle_intents(goal)
    if not intents:
        return None, ""

    toggle_names = list(dict.fromkeys([*toggles_first.keys(), *toggles_last.keys()]))
    # Aynı öğe için çelişkili iki niyet çıkarsa o öğede görüş bildirilmez.
    resolved: dict[str, TogglePolarity | None] = {}
    for intent in intents:
        matched = match_toggle_name(intent.target, toggle_names)
        if matched is None:
            continue
        if matched in resolved and resolved[matched] != intent.polarity:
            resolved[matched] = None
        else:
            resolved[matched] = intent.polarity

    contradictions: list[str] = []
    confirmed = 0
    for name, polarity in resolved.items():
        if polarity is None:
            continue
        last_state = toggles_last.get(name)
        if last_state is None:
            continue
        safe_name = mask_screen_secrets(name)
        if polarity == "on":
            if last_state != "işaretli":
                contradictions.append(
                    f'çelişki: "{safe_name}" açık (işaretli) olmalıydı ama '
                    f'UIA durumu "{last_state}"'
                )
            else:
                confirmed += 1
        elif polarity == "off":
            if last_state != "işaretsiz":
                contradictions.append(
                    f'çelişki: "{safe_name}" kapalı (işaretsiz) olmalıydı ama '
                    f'UIA durumu "{last_state}"'
                )
            else:
                confirmed += 1
        else:  # unchanged
            first_state = toggles_first.get(name)
            if first_state is None:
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
    if confirmed:
        return True, "onay kutusu durumu doğrulandı"
    return None, ""


def _clean_field_name(raw: str) -> str | None:
    """Alan adından öndeki bağlam sözcüklerini ve sondaki kapsayıcı adı temizler."""
    text = _collapse_spaces(_unwrap_quotes(raw)).replace("\u0307", "")
    if not text:
        return None
    lowered = _tr_lower(text)
    folded = _fold_lower(lowered)

    for pattern in (_PREV_ACTION_CONJ_RE, _LEADING_LOCATION_RE, _LEADING_CONJ_RE):
        match = pattern.match(folded)
        if match:
            text = text[match.end() :].strip()
            lowered = _tr_lower(text)
            folded = _fold_lower(lowered)

    prefix = _FIELD_PREFIX_CONTEXT_RE.match(folded)
    if prefix:
        text = text[prefix.end() :].strip()
        lowered = _tr_lower(text)
        folded = _fold_lower(lowered)

    noun = _FIELD_NOUN_RE.search(folded)
    if noun is None:
        return None
    cleaned = text[: noun.start()].strip()
    if not cleaned:
        return None
    if all(w in _GENERIC_STOPWORDS for w in _WORD_RE.findall(_fold(cleaned))):
        return None
    return cleaned


def _last_clause_tail(text: str) -> str:
    """Metindeki son cümlecik sınırından sonraki parçayı döner."""
    last_end = 0
    for boundary in _FIELD_BOUNDARY_RE.finditer(text):
        last_end = boundary.end()
    return text[last_end:]


def _first_clause_head(text: str) -> str:
    """Metindeki ilk cümlecik sınırına kadar olan parçayı döner."""
    boundary = _FIELD_BOUNDARY_RE.search(text)
    return text[: boundary.start()] if boundary is not None else text


def parse_field_value_intents(goal: str) -> tuple[FieldValueIntent, ...]:
    """Hedefte bir alana yazılması açıkça istenen tırnak içi değerleri çıkarır.

    Tırnak içindeki nokta/virgül (ör. `"ayse@ornek.com"`, `"rapor.txt"`) korunur.
    Örnek: `'Ad alanına "Ayşe" yaz'` -> `(FieldValueIntent("Ad", "Ayşe"),)`.
    """
    if not goal or not goal.strip():
        return ()
    intents: list[FieldValueIntent] = []
    consumed_end = 0
    for match in _QUOTED_LITERAL_RE.finditer(goal):
        value = match.group(1) or match.group(2) or match.group(3) or ""
        if not value.strip():
            continue
        before = _last_clause_tail(goal[consumed_end : match.start()])
        after = _first_clause_head(goal[match.end() :])

        after_stripped = after.lstrip().replace("\u0307", "")
        folded_after = _fold(after_stripped)

        field_name = _clean_field_name(before)
        if _WRITE_VERB_DIRECT_RE.match(folded_after):
            intents.append(FieldValueIntent(field_name=field_name, expected_value=value))
            consumed_end = match.end()
            continue
        if field_name is not None and _WRITE_VERB_WITH_FIELD_RE.match(folded_after):
            intents.append(FieldValueIntent(field_name=field_name, expected_value=value))
            consumed_end = match.end()
            continue

        # Alternatif Türkçe dizilim: '"Ayşe" değerini Ad alanına yaz'
        alt = _ALT_ORDER_FIELD_RE.match(folded_after)
        if alt is not None:
            raw_field = after_stripped[alt.start("field") : alt.end("field")].strip()
            raw_field = _collapse_spaces(_unwrap_quotes(raw_field))
            if raw_field:
                intents.append(FieldValueIntent(field_name=raw_field, expected_value=value))
                consumed_end = match.end()
    return tuple(intents)


def _exposed_edit_values(elements: Sequence[UiElement]) -> dict[str, tuple[str, bool]]:
    """UIA `Edit` öğelerinden açıkça `"Ad: Değer"` biçiminde değer taşıyanları ayıklar.

    `<parola>` alanları ve aynı adlı belirsiz alanlar dışarıda bırakılır.
    """
    values: dict[str, tuple[str, bool]] = {}
    ambiguous: set[str] = set()
    for item in elements:
        if item.kind != "Edit":
            continue
        if item.name == "<parola>" or ": " not in item.name:
            continue
        label, value = item.name.split(": ", 1)
        label = label.strip()
        if not label or label == "<parola>":
            continue
        if label in values:
            ambiguous.add(label)
        values[label] = (value, item.focused)
    return {label: pair for label, pair in values.items() if label not in ambiguous}


def check_field_value_rule(
    goal: str,
    elements: Sequence[UiElement],
) -> tuple[bool | None, str]:
    """Hedefteki tırnak içi alan değeri ile doğrulama anındaki UIA alan değerini karşılaştırır.

    Yalnız UIA `Edit` öğesi değerini açıkça sunuyorsa çalışır; form kapanmışsa veya alan
    değeri UIA'da yoksa görüş bildirmez (`None`). Ham alan içeriğini denetime yazmaz.
    """
    if not elements:
        return None, ""
    intents = parse_field_value_intents(goal)
    if not intents:
        return None, ""
    exposed = _exposed_edit_values(elements)
    if not exposed:
        return None, ""

    labels = list(exposed.keys())
    contradictions: list[str] = []
    confirmed = 0
    for intent in intents:
        matched: str | None
        if intent.field_name is not None:
            matched = match_toggle_name(intent.field_name, labels)
        else:
            focused_labels = [lbl for lbl, (_val, foc) in exposed.items() if foc]
            if len(focused_labels) == 1:
                matched = focused_labels[0]
            elif len(labels) == 1:
                matched = labels[0]
            else:
                matched = None
        if matched is None:
            continue
        actual_value = exposed[matched][0]
        if actual_value.strip() != intent.expected_value.strip():
            safe_label = mask_screen_secrets(matched)
            contradictions.append(
                f'çelişki: "{safe_label}" alanının değeri hedefteki beklenen metinle uyuşmuyor'
            )
        else:
            confirmed += 1

    if contradictions:
        return False, "; ".join(contradictions)
    if confirmed:
        return True, "alan değeri doğrulandı"
    return None, ""
