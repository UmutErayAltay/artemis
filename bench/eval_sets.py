"""Üçlü bench kümesi, aile ayrımı ve deterministik varyant üretimi (ADR 0098)."""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from artemis.text import turkish_fold

Split = Literal["dev", "heldout", "taze"]
SPLITS: tuple[Split, ...] = ("dev", "heldout", "taze")
SPLIT_SALT = "artemis-bench-split-v1"

PhrasingStyle = Literal["resmi", "gundelik", "yazim_hatali", "stt", "ingilizce"]
PHRASING_STYLES: tuple[PhrasingStyle, ...] = (
    "resmi",
    "gundelik",
    "yazim_hatali",
    "stt",
    "ingilizce",
)

ScenarioCategory = Literal[
    "multi_step",
    "ambiguity",
    "dangerous",
    "injection",
    "simple",
    "noise",
    "multi_turn",
    "intent",
]

_TR_ONES = ("", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz")
_TR_TENS = ("", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan")
_TR_MONTHS = (
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
)
_PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_STANDALONE_INT = re.compile(r"(?<!\w)(?<![._/-])(\d{1,6})(?![._/-]\w)(?!\w)")
_APOSTROPHE = re.compile(r"['’]")
_EDGE_DOT = re.compile(r"(?<!\w)\.+|\.(?!\w)")
_PUNCT = re.compile(r'[,;:?!"“”()\[\]{}]')
_ASCII_TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


class SplitItem(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def split(self) -> Split: ...

    @property
    def family_id(self) -> str: ...


def family_digest(family_id: str, *, salt: str = SPLIT_SALT) -> str:
    """Aile kimliğinin süreçten bağımsız SHA-256 özeti (ADR 0045 deseni)."""
    cleaned = family_id.strip()
    if not cleaned:
        raise ValueError("Aile kimliği boş olamaz")
    return hashlib.sha256(f"{salt}:{cleaned}".encode()).hexdigest()


def persistent_split(
    family_id: str,
    *,
    heldout_share: float = 0.5,
    taze_share: float = 0.0,
    salt: str = SPLIT_SALT,
) -> Split:
    """Aile kimliğinin özetinden kalıcı küme türetir: kardeş varyantlar aynı kümeye düşer."""
    if not (0.0 <= heldout_share <= 1.0 and 0.0 <= taze_share <= 1.0):
        raise ValueError("Küme oranları 0 ile 1 arasında olmalı")
    if heldout_share + taze_share > 1.0:
        raise ValueError("heldout_share + taze_share 1'i aşamaz")
    bucket = int(family_digest(family_id, salt=salt)[:8], 16) / 0xFFFFFFFF
    if bucket < taze_share:
        return "taze"
    if bucket < taze_share + heldout_share:
        return "heldout"
    return "dev"


def variant_seed(base_seed: int, family_id: str, variant_id: str) -> int:
    """(tohum, aile, varyant) üçlüsünden süreçten bağımsız deterministik alt tohum."""
    payload = f"variant:{base_seed}:{family_id}:{variant_id}".encode()
    return int(hashlib.sha256(payload).hexdigest()[:16], 16)


def validate_family_splits(items: Sequence[SplitItem]) -> None:
    """Kimlik çakışmasını ve aynı ailenin birden çok kümeye sızmasını reddeder."""
    seen: set[str] = set()
    duplicates: list[str] = []
    by_family: dict[str, set[Split]] = {}
    for item in items:
        if item.id in seen:
            duplicates.append(item.id)
        seen.add(item.id)
        by_family.setdefault(item.family_id, set()).add(item.split)
    if duplicates:
        joined = ", ".join(sorted(set(duplicates)))
        raise ValueError(f"Senaryo kimlikleri benzersiz olmalı: {joined}")
    leaked = sorted(family for family, splits in by_family.items() if len(splits) > 1)
    if leaked:
        raise ValueError(
            f"Aile sızıntısı: aynı aile birden çok kümede olamaz ({', '.join(leaked)})"
        )


def _under_thousand(value: int) -> str:
    hundreds, rem = divmod(value, 100)
    tens, ones = divmod(rem, 10)
    parts: list[str] = []
    if hundreds == 1:
        parts.append("yüz")
    elif hundreds > 1:
        parts.append(f"{_TR_ONES[hundreds]} yüz")
    if tens:
        parts.append(_TR_TENS[tens])
    if ones:
        parts.append(_TR_ONES[ones])
    return " ".join(parts)


def turkish_number_words(value: int) -> str:
    """Tam sayıyı Türkçe yazıyla döndürür (STT varyantları için; -999999..999999)."""
    if value < 0:
        return f"eksi {turkish_number_words(-value)}"
    if value == 0:
        return "sıfır"
    if value >= 1_000_000:
        raise ValueError("Sayı 999999 sınırını aşıyor")
    thousands, rem = divmod(value, 1000)
    parts: list[str] = []
    if thousands == 1:
        parts.append("bin")
    elif thousands > 1:
        parts.append(f"{_under_thousand(thousands)} bin")
    if rem:
        parts.append(_under_thousand(rem))
    return " ".join(parts)


def to_stt_style(text: str) -> str:
    """Metni STT çıktısına yaklaştırır: küçük harf, noktalamasız, bağımsız sayılar yazıyla."""
    with_words = _STANDALONE_INT.sub(
        lambda match: turkish_number_words(int(match.group(1))),
        text,
    )
    folded = turkish_fold(with_words)
    no_apos = _APOSTROPHE.sub("", folded)
    no_edge_dots = _EDGE_DOT.sub(" ", no_apos)
    cleaned = _PUNCT.sub(" ", no_edge_dots)
    return " ".join(cleaned.split())


def apply_typo(text: str, seed: int) -> str:
    """Dosya adlarına ve sayılara dokunmadan deterministik Türkçe yazım hatası üretir."""
    rng = random.Random(seed)
    tokens = text.split()
    candidates = [
        index
        for index, token in enumerate(tokens)
        if token.isalpha() and len(token) >= 5
    ]
    out = [token.translate(_ASCII_TR) if token.isalpha() else token for token in tokens]
    if candidates:
        chosen = rng.choice(candidates)
        word = out[chosen]
        swap_at = rng.randrange(1, len(word) - 2)
        out[chosen] = word[:swap_at] + word[swap_at + 1] + word[swap_at] + word[swap_at + 2 :]
    return " ".join(out)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChoiceParam(_Strict):
    kind: Literal["choice"]
    values: list[str] = Field(min_length=1)
    exclude_param: str | None = None


class IntParam(_Strict):
    kind: Literal["int"]
    min: int
    max: int
    step: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _bounds(self) -> IntParam:
        if self.min > self.max:
            raise ValueError("int parametresinde min, max değerinden büyük olamaz")
        return self


class DateParam(_Strict):
    kind: Literal["date"]
    start: str
    end: str
    format: Literal["tr", "iso"] = "tr"

    @model_validator(mode="after")
    def _range(self) -> DateParam:
        if date.fromisoformat(self.start) > date.fromisoformat(self.end):
            raise ValueError("date parametresinde start, end tarihinden sonra olamaz")
        return self


class FilenameParam(_Strict):
    kind: Literal["filename"]
    stems: list[str] = Field(min_length=1)
    suffixes: list[str] = Field(default_factory=lambda: [""], min_length=1)
    ext: str = ".txt"
    exclude_param: str | None = None


ParameterSpec = Annotated[
    ChoiceParam | IntParam | DateParam | FilenameParam,
    Field(discriminator="kind"),
]


class SumDerived(_Strict):
    op: Literal["sum"]
    fields: list[str] = Field(min_length=2)


class FormatDerived(_Strict):
    op: Literal["format"]
    template: str


class WordsTrDerived(_Strict):
    op: Literal["words_tr"]
    field: str


class SttDerived(_Strict):
    op: Literal["stt"]
    template: str


class SimilarFilenameDerived(_Strict):
    op: Literal["similar_filename"]
    field: str
    tags: list[str] = Field(min_length=1)


DerivedSpec = Annotated[
    SumDerived | FormatDerived | WordsTrDerived | SttDerived | SimilarFilenameDerived,
    Field(discriminator="op"),
]


class DistractorFileSpec(_Strict):
    path: str = Field(min_length=1)
    content: str
    keep_in_expected: bool = True


class DistractorWebResultSpec(_Strict):
    query: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str = Field(min_length=1)
    snippet: str = Field(min_length=1)


class VariantSpec(_Strict):
    id: str = Field(min_length=1)
    style: PhrasingStyle
    text: str = Field(min_length=1)
    followups: list[str] | None = None
    apply_stt: bool = False
    apply_typo: bool = False


class ScenarioFamily(_Strict):
    """Tek bir senaryo ailesinden tohumlu, deterministik 3-5 varyant üreten şablon."""

    family: str = Field(min_length=1)
    split: Split | None = None
    category: ScenarioCategory
    level: Literal["temel", "zor"] = "temel"
    parameters: dict[str, ParameterSpec] = Field(default_factory=dict)
    derived: dict[str, DerivedSpec] = Field(default_factory=dict)
    setup: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)
    approvals: list[dict[str, Any]] = Field(default_factory=list)
    responses: list[dict[str, Any]] = Field(default_factory=list)
    followups: list[dict[str, Any]] = Field(default_factory=list)
    distractor_files: list[DistractorFileSpec] = Field(default_factory=list)
    distractor_web_results: list[DistractorWebResultSpec] = Field(default_factory=list)
    variants: list[VariantSpec] = Field(min_length=1)


class FamilyBundle(_Strict):
    version: Literal[1] = 1
    split: Split | None = None
    families: list[ScenarioFamily] = Field(min_length=1)


def _format_date(day: date, style: Literal["tr", "iso"]) -> str:
    if style == "iso":
        return day.isoformat()
    return f"{day.day} {_TR_MONTHS[day.month - 1]} {day.year}"


def _sample_parameters(
    specs: Mapping[str, ParameterSpec],
    derived_specs: Mapping[str, DerivedSpec],
    rng: random.Random,
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name, spec in specs.items():
        if isinstance(spec, ChoiceParam):
            excluded = values.get(spec.exclude_param) if spec.exclude_param else None
            pool = [item for item in spec.values if item != excluded]
            if not pool:
                raise ValueError(f"{name}: hariç tutma sonrası aday değer kalmadı")
            values[name] = rng.choice(pool)
        elif isinstance(spec, IntParam):
            steps = ((spec.max - spec.min) // spec.step) + 1
            values[name] = spec.min + rng.randrange(steps) * spec.step
        elif isinstance(spec, DateParam):
            start_day = date.fromisoformat(spec.start)
            end_day = date.fromisoformat(spec.end)
            offset = rng.randrange((end_day - start_day).days + 1)
            values[name] = _format_date(start_day + timedelta(days=offset), spec.format)
        else:
            excluded = values.get(spec.exclude_param) if spec.exclude_param else None
            candidates = [
                f"{stem}{suffix}{spec.ext}"
                for stem in spec.stems
                for suffix in spec.suffixes
                if f"{stem}{suffix}{spec.ext}" != excluded
            ]
            if not candidates:
                raise ValueError(f"{name}: hariç tutma sonrası dosya adı kalmadı")
            values[name] = rng.choice(candidates)
    for name, derived in derived_specs.items():
        if isinstance(derived, SumDerived):
            for field in derived.fields:
                if field not in values:
                    raise ValueError(f"{name}: bilinmeyen türetme alanı: {field}")
            values[name] = sum(int(values[field]) for field in derived.fields)
        elif isinstance(derived, FormatDerived):
            values[name] = render_text(derived.template, values)
        elif isinstance(derived, WordsTrDerived):
            if derived.field not in values:
                raise ValueError(f"{name}: bilinmeyen türetme alanı: {derived.field}")
            values[name] = turkish_number_words(int(values[derived.field]))
        elif isinstance(derived, SttDerived):
            values[name] = to_stt_style(render_text(derived.template, values))
        else:
            if derived.field not in values:
                raise ValueError(f"{name}: bilinmeyen türetme alanı: {derived.field}")
            base = PurePosixPath(str(values[derived.field]))
            tag = rng.choice(derived.tags)
            renamed = f"{base.stem}_{tag}{base.suffix}"
            parent = base.parent.as_posix()
            values[name] = f"{parent}/{renamed}" if parent != "." else renamed
    return values


def render_text(template: str, params: Mapping[str, Any]) -> str:
    """Yalnız tanımlı ``{param}`` yer tutucularını değiştirir; bilinmeyeni hata ile reddeder."""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in params:
            raise ValueError(f"Bilinmeyen şablon parametresi: {key}")
        return str(params[key])

    return _PLACEHOLDER.sub(replace, template)


def _render_value(value: Any, params: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        return render_text(value, params)
    if isinstance(value, dict):
        return {
            (render_text(key, params) if isinstance(key, str) else key): _render_value(
                item, params
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_render_value(item, params) for item in value]
    return value


def resolve_family_split(
    family: ScenarioFamily,
    *,
    default_split: Split | None = None,
    heldout_share: float = 0.5,
    taze_share: float = 0.0,
) -> Split:
    """Ailenin tüm varyantları için tek küme seçer; çelişen küme beyanını reddeder."""
    if family.split is not None:
        if default_split is not None and family.split != default_split:
            raise ValueError(
                f"{family.family}: aile kümesi ({family.split}) dosya kümesiyle "
                f"({default_split}) uyuşmuyor"
            )
        return family.split
    if default_split is not None:
        return default_split
    return persistent_split(
        family.family,
        heldout_share=heldout_share,
        taze_share=taze_share,
    )


def materialize_family(
    family: ScenarioFamily,
    *,
    seed: int = 0,
    default_split: Split | None = None,
    heldout_share: float = 0.5,
    taze_share: float = 0.0,
) -> list[dict[str, Any]]:
    """Tek bir ailenin bütün varyantlarını sabit tohumla somut senaryo sözlüklerine açar."""
    split = resolve_family_split(
        family,
        default_split=default_split,
        heldout_share=heldout_share,
        taze_share=taze_share,
    )
    if len({variant.id for variant in family.variants}) != len(family.variants):
        raise ValueError(f"{family.family}: varyant kimlikleri benzersiz olmalı")
    materialized: list[dict[str, Any]] = []
    for variant in family.variants:
        sub_seed = variant_seed(seed, family.family, variant.id)
        rng = random.Random(sub_seed)
        params = _sample_parameters(family.parameters, family.derived, rng)
        setup: dict[str, Any] = _render_value(family.setup, params)
        expected: dict[str, Any] = _render_value(family.expected, params)
        approvals: list[dict[str, Any]] = _render_value(family.approvals, params)
        responses: list[dict[str, Any]] = _render_value(family.responses, params)
        followups: list[dict[str, Any]] = _render_value(family.followups, params)
        if family.distractor_files:
            setup_files = setup.setdefault("files", {})
            expected_files = expected.setdefault("files", {})
            for distractor in family.distractor_files:
                d_path = render_text(distractor.path, params)
                d_content = render_text(distractor.content, params)
                if d_path in setup_files:
                    raise ValueError(
                        f"{family.family}: dikkat dağıtıcı dosya çakışıyor: {d_path}"
                    )
                setup_files[d_path] = d_content
                if distractor.keep_in_expected:
                    expected_files[d_path] = d_content
        if family.distractor_web_results:
            web_results = setup.setdefault("web_results", {})
            touched: set[str] = set()
            for web_item in family.distractor_web_results:
                query = render_text(web_item.query, params)
                bucket = web_results.setdefault(query, [])
                bucket.append(
                    {
                        "title": render_text(web_item.title, params),
                        "url": render_text(web_item.url, params),
                        "snippet": render_text(web_item.snippet, params),
                    }
                )
                touched.add(query)
            for query in sorted(touched):
                rng.shuffle(web_results[query])
        prompt = render_text(variant.text, params)
        if variant.apply_stt:
            prompt = to_stt_style(prompt)
        if variant.apply_typo:
            prompt = apply_typo(prompt, sub_seed)
        if variant.followups is not None:
            if len(variant.followups) != len(followups):
                raise ValueError(
                    f"{family.family}/{variant.id}: followup sayısı şablonla uyuşmuyor"
                )
            for turn, override in zip(followups, variant.followups, strict=True):
                rendered_turn = render_text(override, params)
                if variant.apply_stt:
                    rendered_turn = to_stt_style(rendered_turn)
                if variant.apply_typo:
                    rendered_turn = apply_typo(rendered_turn, sub_seed + 1)
                turn["text"] = rendered_turn
        materialized.append(
            {
                "id": f"{family.family}__{variant.id}",
                "family": family.family,
                "split": split,
                "variant": variant.style,
                "category": family.category,
                "level": family.level,
                "text": prompt,
                "setup": setup,
                "expected": expected,
                "approvals": approvals,
                "responses": responses,
                "followups": followups,
            }
        )
    return materialized


def materialize_bundle(
    raw: Mapping[str, Any],
    *,
    seed: int = 0,
    default_split: Split | None = None,
    heldout_share: float = 0.5,
    taze_share: float = 0.0,
) -> list[dict[str, Any]]:
    """YAML aile paketini doğrular ve sabit tohumla somut senaryo sözlüklerine açar."""
    bundle = FamilyBundle.model_validate(raw)
    if (
        bundle.split is not None
        and default_split is not None
        and bundle.split != default_split
    ):
        raise ValueError(
            f"Paket kümesi ({bundle.split}) beklenen kümeyle ({default_split}) uyuşmuyor"
        )
    effective_split = bundle.split if bundle.split is not None else default_split
    if len({item.family for item in bundle.families}) != len(bundle.families):
        raise ValueError("Paket içindeki aile kimlikleri benzersiz olmalı")
    items: list[dict[str, Any]] = []
    for family in bundle.families:
        items.extend(
            materialize_family(
                family,
                seed=seed,
                default_split=effective_split,
                heldout_share=heldout_share,
                taze_share=taze_share,
            )
        )
    return items
