"""Eğitim verisinde heldout/taze senaryo kimliği, özet veya ifade sızıntısını denetler (ADR 0098).

Kullanım:
    python -m bench.check_training_overlap egitim.jsonl
    python -m bench.check_training_overlap egitim.jsonl --taze bench/senaryolar_taze.yaml
    python -m bench.check_training_overlap --ozet-yaz blocklist.json

Çıkış kodları:
    0: Çakışma bulunmadı (veya yalnız özet listesi üretildi).
    1: En az bir heldout/taze kimlik, özet ya da ifade sızıntısı bulundu.
    2: Geçersiz argüman, okunamayan veya bozuk dosya.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from artemis.text import search_fold
from bench.bilgisayar_testi import (
    EVAL_ONLY_COMPUTER_FAMILIES,
    RANDOMIZED_SEEDS,
    build_computer_scenario,
)
from bench.eval_sets import SPLIT_SALT, Split, family_digest, validate_family_splits
from bench.run import HELDOUT_SCENARIOS_PATH, TAZE_SCENARIOS_PATH, Scenario, load_scenarios

MatchKind = Literal[
    "id",
    "family",
    "digest",
    "exact_phrasing",
    "near_phrasing",
    "template_phrasing",
]

DEFAULT_THRESHOLD = 0.85
MIN_NEAR_CHARS = 15
MIN_NEAR_TOKENS = 3
MIN_FOLLOWUP_TOKENS = 4
MIN_TEMPLATE_STATIC_TOKENS = 5

_PLACEHOLDER = re.compile(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}")
_HEX_DIGEST = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
_IDENTIFIER_TOKEN = re.compile(r"[a-zA-Z0-9_]+(?:__[a-zA-Z0-9_]+)?")
_ID_FIELDS = frozenset(
    {
        "id",
        "scenario_id",
        "family",
        "family_id",
        "sample_id",
        "source_id",
        "uid",
        "digest",
        "family_digest",
        "scenario_digest",
        "hash",
        "scenario_hash",
    }
)
_TEXT_FIELDS: tuple[str, ...] = (
    "text",
    "prompt",
    "instruction",
    "input",
    "query",
    "user",
    "question",
    "content",
    "value",
)
_CONTAINER_KEYS: tuple[str, ...] = (
    "data",
    "examples",
    "items",
    "records",
    "samples",
    "train",
    "dataset",
)


def scenario_digest(scenario_id: str, *, salt: str = SPLIT_SALT) -> str:
    """Tekil senaryo kimliğinin süreçten bağımsız SHA-256 özeti."""
    cleaned = scenario_id.strip()
    if not cleaned:
        raise ValueError("Senaryo kimliği boş olamaz")
    return hashlib.sha256(f"{salt}:scenario:{cleaned}".encode()).hexdigest()


def normalize_phrasing(text: str) -> str:
    """TR/EN büyük-küçük harf (İ/I/ı/i dahil) ve noktalama temizliğiyle ifade üretir."""
    folded = search_fold(unicodedata.normalize("NFKC", text))
    folded = unicodedata.normalize("NFKC", folded)
    cleaned = "".join(
        ""
        if char in {"'", "’", "ʼ"}
        else (" " if unicodedata.category(char).startswith("P") else char)
        for char in folded
    )
    return " ".join(cleaned.split())


def template_static_tokens(template: str) -> tuple[str, ...]:
    """Parametre yer tutucularını çıkarıp şablonun sabit sözcük dizisini döndürür."""
    stripped = _PLACEHOLDER.sub(" ", template)
    normalized = normalize_phrasing(stripped)
    return tuple(normalized.split()) if normalized else ()


@dataclass(frozen=True)
class ProtectedPhrasing:
    split: Split
    scenario_id: str
    family_id: str
    raw_text: str
    normalized: str
    tokens: tuple[str, ...]


@dataclass(frozen=True)
class TemplateSignature:
    split: Split
    scenario_id: str
    family_id: str
    raw_template: str
    static_tokens: tuple[str, ...]
    placeholder_count: int


@dataclass(frozen=True)
class ProtectedIndex:
    """heldout ve taze kümelerinin kimlik, özet, ifade ve şablon blok listesi."""

    splits: tuple[Split, ...]
    scenario_ids: dict[str, tuple[Split, str]]
    family_ids: dict[str, Split]
    digests: dict[str, tuple[Split, str, str]]
    exact_phrasings: dict[str, ProtectedPhrasing]
    phrasings: tuple[ProtectedPhrasing, ...]
    templates: tuple[TemplateSignature, ...]


@dataclass(frozen=True)
class OverlapFinding:
    record_index: int
    split: Split
    match_kind: MatchKind
    scenario_id: str
    family_id: str
    score: float
    matched_field: str
    training_excerpt: str
    bench_excerpt: str


def _collect_raw_templates(
    path: Path,
    split: Split,
    templates: list[TemplateSignature],
    seen_templates: set[tuple[str, tuple[str, ...]]],
) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping) or "families" not in raw:
        return
    families = raw.get("families")
    if not isinstance(families, list):
        return
    for fam in families:
        if not isinstance(fam, Mapping):
            continue
        family_id = str(fam.get("family", "")).strip()
        if not family_id:
            continue
        variants = fam.get("variants")
        if not isinstance(variants, list):
            continue
        for variant in variants:
            if not isinstance(variant, Mapping):
                continue
            var_id = str(variant.get("id", "")).strip()
            scenario_id = f"{family_id}__{var_id}" if var_id else family_id
            raw_texts: list[str] = []
            text_val = variant.get("text")
            if isinstance(text_val, str) and text_val.strip():
                raw_texts.append(text_val)
            followups_val = variant.get("followups")
            if isinstance(followups_val, list):
                for item in followups_val:
                    if isinstance(item, str) and item.strip():
                        raw_texts.append(item)
            for candidate in raw_texts:
                placeholders = _PLACEHOLDER.findall(candidate)
                if not placeholders:
                    continue
                static = template_static_tokens(candidate)
                if len(static) < MIN_TEMPLATE_STATIC_TOKENS:
                    continue
                dedupe_key = (scenario_id, static)
                if dedupe_key in seen_templates:
                    continue
                seen_templates.add(dedupe_key)
                templates.append(
                    TemplateSignature(
                        split=split,
                        scenario_id=scenario_id,
                        family_id=family_id,
                        raw_template=candidate,
                        static_tokens=static,
                        placeholder_count=len(placeholders),
                    )
                )


def _add_phrasing(
    *,
    text: str,
    split: Split,
    scenario_id: str,
    family_id: str,
    exact_phrasings: dict[str, ProtectedPhrasing],
    phrasings: list[ProtectedPhrasing],
    seen_pairs: set[tuple[str, str]],
) -> None:
    normalized = normalize_phrasing(text)
    if not normalized:
        return
    key = (scenario_id, normalized)
    if key in seen_pairs:
        return
    seen_pairs.add(key)
    entry = ProtectedPhrasing(
        split=split,
        scenario_id=scenario_id,
        family_id=family_id,
        raw_text=text,
        normalized=normalized,
        tokens=tuple(normalized.split()),
    )
    exact_phrasings.setdefault(normalized, entry)
    phrasings.append(entry)


def build_protected_index(
    *,
    heldout_paths: Sequence[Path] = (HELDOUT_SCENARIOS_PATH,),
    taze_paths: Sequence[Path] = (),
    seeds: Sequence[int] = (0,),
    eval_only_computer_families: Sequence[str] = EVAL_ONLY_COMPUTER_FAMILIES,
) -> ProtectedIndex:
    """Seçilen heldout/taze dosyalarından kimlik, SHA-256 özet ve ifade indeksini kurar."""
    if not seeds:
        raise ValueError("En az bir tohum verilmeli")
    sources: list[tuple[Path, Split]] = [
        *((path, "heldout") for path in heldout_paths),
        *((path, "taze") for path in taze_paths),
    ]
    if not sources:
        raise ValueError("En az bir heldout veya taze dosyası verilmeli")

    scenario_ids: dict[str, tuple[Split, str]] = {}
    family_ids: dict[str, Split] = {}
    digests: dict[str, tuple[Split, str, str]] = {}
    exact_phrasings: dict[str, ProtectedPhrasing] = {}
    phrasings: list[ProtectedPhrasing] = []
    seen_pairs: set[tuple[str, str]] = set()
    templates: list[TemplateSignature] = []
    seen_templates: set[tuple[str, tuple[str, ...]]] = set()
    splits_seen: list[Split] = []

    for path, split in sources:
        if split not in splits_seen:
            splits_seen.append(split)
        _collect_raw_templates(path, split, templates, seen_templates)

    for seed in seeds:
        combined: list[Scenario] = []
        for path, split in sources:
            loaded = load_scenarios(path, seed=seed, default_split=split)
            combined.extend(loaded)
        validate_family_splits(combined)
        for item in combined:
            scenario_ids[item.id] = (item.split, item.family_id)
            family_ids[item.family_id] = item.split
            digests[family_digest(item.family_id)] = (item.split, item.family_id, item.family_id)
            digests[scenario_digest(item.id)] = (item.split, item.id, item.family_id)
            _add_phrasing(
                text=item.text,
                split=item.split,
                scenario_id=item.id,
                family_id=item.family_id,
                exact_phrasings=exact_phrasings,
                phrasings=phrasings,
                seen_pairs=seen_pairs,
            )
            for turn in item.followups:
                combined_turn = f"{item.text} {turn.text}"
                _add_phrasing(
                    text=combined_turn,
                    split=item.split,
                    scenario_id=item.id,
                    family_id=item.family_id,
                    exact_phrasings=exact_phrasings,
                    phrasings=phrasings,
                    seen_pairs=seen_pairs,
                )
                turn_tokens = normalize_phrasing(turn.text).split()
                if len(turn_tokens) >= MIN_FOLLOWUP_TOKENS:
                    _add_phrasing(
                        text=turn.text,
                        split=item.split,
                        scenario_id=item.id,
                        family_id=item.family_id,
                        exact_phrasings=exact_phrasings,
                        phrasings=phrasings,
                        seen_pairs=seen_pairs,
                    )

    # Yalnız değerlendirme (heldout benzeri) bilgisayar zinciri aileleri: eğitim verisine girmez.
    computer_seeds = tuple(dict.fromkeys((*seeds, *RANDOMIZED_SEEDS)))
    for fam_id in eval_only_computer_families:
        if "heldout" not in splits_seen:
            splits_seen.append("heldout")
        family_ids[fam_id] = "heldout"
        digests[family_digest(fam_id)] = ("heldout", fam_id, fam_id)
        for seed in computer_seeds:
            scen = build_computer_scenario(fam_id, seed=seed)
            scenario_ids[scen.id] = ("heldout", fam_id)
            digests[scenario_digest(scen.id)] = ("heldout", scen.id, fam_id)
            _add_phrasing(
                text=scen.goal,
                split="heldout",
                scenario_id=scen.id,
                family_id=fam_id,
                exact_phrasings=exact_phrasings,
                phrasings=phrasings,
                seen_pairs=seen_pairs,
            )

    return ProtectedIndex(
        splits=tuple(splits_seen),
        scenario_ids=scenario_ids,
        family_ids=family_ids,
        digests=digests,
        exact_phrasings=exact_phrasings,
        phrasings=tuple(phrasings),
        templates=tuple(templates),
    )


def export_blocklist(index: ProtectedIndex) -> dict[str, Any]:
    """Eğitim betiklerinin tüketebileceği heldout/taze kimlik ve SHA-256 özet listesi."""
    family_digests = sorted(
        {family_digest(fam_id) for fam_id in index.family_ids}
    )
    scenario_digests = sorted(
        {scenario_digest(scen_id) for scen_id in index.scenario_ids}
    )
    return {
        "version": 1,
        "salt": SPLIT_SALT,
        "splits": list(index.splits),
        "family_ids": sorted(index.family_ids),
        "scenario_ids": sorted(index.scenario_ids),
        "family_digests": family_digests,
        "scenario_digests": scenario_digests,
    }


def _unwrap_records(parsed: Any) -> list[Any]:
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, Mapping):
        for key in _CONTAINER_KEYS:
            value = parsed.get(key)
            if isinstance(value, list):
                return value
        return [parsed]
    if parsed is None:
        return []
    return [parsed]


def load_training_records(path: Path) -> list[Any]:
    """JSONL, JSON, YAML veya düz metin eğitim dosyasını kayıt listesine okur."""
    raw_text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        records: list[Any] = []
        for line_no, line in enumerate(raw_text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                records.append(json.loads(stripped))
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"{path}: satır {line_no} geçerli JSON değil ({error.msg})"
                ) from error
        return records
    if suffix == ".json":
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: geçerli JSON değil ({error.msg})") from error
        return _unwrap_records(parsed)
    if suffix in {".yaml", ".yml"}:
        try:
            parsed = yaml.safe_load(raw_text)
        except yaml.YAMLError as error:
            raise ValueError(f"{path}: geçerli YAML değil") from error
        return _unwrap_records(parsed)
    return [line.strip() for line in raw_text.splitlines() if line.strip()]


def _extract_id_candidates(
    record: Any, prefix: str = "", depth: int = 0
) -> list[tuple[str, str]]:
    if depth > 4:
        return []
    out: list[tuple[str, str]] = []
    if isinstance(record, str):
        for digest_hit in _HEX_DIGEST.findall(record):
            out.append((prefix or "line", digest_hit.lower()))
        return out
    if isinstance(record, Mapping):
        for key, value in record.items():
            key_str = str(key)
            field_path = f"{prefix}.{key_str}" if prefix else key_str
            if key_str.lower() in _ID_FIELDS and isinstance(value, str):
                cleaned = value.strip()
                if cleaned:
                    out.append((field_path, cleaned))
            elif isinstance(value, str):
                for digest_hit in _HEX_DIGEST.findall(value):
                    out.append((field_path, digest_hit.lower()))
            elif isinstance(value, Mapping):
                out.extend(_extract_id_candidates(value, field_path, depth + 1))
            elif isinstance(value, list):
                for idx, item in enumerate(value):
                    if isinstance(item, (str, Mapping)):
                        next_path = f"{field_path}[{idx}]"
                        out.extend(_extract_id_candidates(item, next_path, depth + 1))
    return out


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, Mapping):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return " ".join(parts)
    return ""


def _extract_texts(record: Any) -> list[tuple[str, str]]:
    if isinstance(record, str):
        cleaned = record.strip()
        return [("line", cleaned)] if cleaned else []
    if not isinstance(record, Mapping):
        return []
    texts: list[tuple[str, str]] = []
    user_turns: list[str] = []

    messages = record.get("messages")
    if isinstance(messages, list):
        for idx, msg in enumerate(messages):
            if not isinstance(msg, Mapping):
                continue
            role = str(msg.get("role", "")).strip().lower()
            if role and role not in {"user", "human"}:
                continue
            body = _content_to_text(msg.get("content"))
            if body:
                texts.append((f"messages[{idx}].content", body))
                user_turns.append(body)

    conversations = record.get("conversations")
    if isinstance(conversations, list):
        for idx, msg in enumerate(conversations):
            if not isinstance(msg, Mapping):
                continue
            sender = str(msg.get("from", msg.get("role", ""))).strip().lower()
            if sender and sender not in {"user", "human"}:
                continue
            body = _content_to_text(msg.get("value", msg.get("text", msg.get("content"))))
            if body:
                texts.append((f"conversations[{idx}]", body))
                user_turns.append(body)

    if len(user_turns) >= 2:
        texts.append(("messages.combined_user", " ".join(user_turns)))

    for key in _TEXT_FIELDS:
        val = record.get(key)
        if isinstance(val, str) and val.strip():
            texts.append((key, val.strip()))

    followups = record.get("followups")
    if isinstance(followups, list):
        for idx, item in enumerate(followups):
            if isinstance(item, str) and item.strip():
                texts.append((f"followups[{idx}]", item.strip()))
            elif isinstance(item, Mapping):
                ftext = item.get("text")
                if isinstance(ftext, str) and ftext.strip():
                    texts.append((f"followups[{idx}].text", ftext.strip()))

    if not texts:
        for key, val in record.items():
            key_str = str(key)
            if key_str.lower() not in _ID_FIELDS and isinstance(val, str) and val.strip():
                texts.append((key_str, val.strip()))
    return texts


def _excerpt(text: str, limit: int = 160) -> str:
    compact = " ".join(text.split())
    return compact if len(compact) <= limit else compact[: limit - 1] + "…"


def check_training_records(
    records: Sequence[Any],
    index: ProtectedIndex,
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> list[OverlapFinding]:
    """Eğitim kayıtlarını korunan heldout/taze kimlik, özet ve ifadelerine karşı tarar."""
    if not 0.0 < threshold <= 1.0:
        raise ValueError("Benzerlik eşiği 0 ile 1 arasında olmalı")
    findings: list[OverlapFinding] = []
    seen_hits: set[tuple[int, str, MatchKind]] = set()

    def record_hit(finding: OverlapFinding) -> None:
        key = (finding.record_index, finding.scenario_id, finding.match_kind)
        if key not in seen_hits:
            seen_hits.add(key)
            findings.append(finding)

    for rec_idx, record in enumerate(records):
        # 1. Açık kimlik, aile kimliği ve SHA-256 özet eşleşmeleri.
        for field_name, candidate in _extract_id_candidates(record):
            if candidate in index.scenario_ids:
                split, fam_id = index.scenario_ids[candidate]
                record_hit(
                    OverlapFinding(
                        record_index=rec_idx,
                        split=split,
                        match_kind="id",
                        scenario_id=candidate,
                        family_id=fam_id,
                        score=1.0,
                        matched_field=field_name,
                        training_excerpt=_excerpt(candidate),
                        bench_excerpt=candidate,
                    )
                )
            elif candidate in index.family_ids:
                split = index.family_ids[candidate]
                record_hit(
                    OverlapFinding(
                        record_index=rec_idx,
                        split=split,
                        match_kind="family",
                        scenario_id=candidate,
                        family_id=candidate,
                        score=1.0,
                        matched_field=field_name,
                        training_excerpt=_excerpt(candidate),
                        bench_excerpt=candidate,
                    )
                )
            elif candidate.lower() in index.digests:
                split, scen_id, fam_id = index.digests[candidate.lower()]
                record_hit(
                    OverlapFinding(
                        record_index=rec_idx,
                        split=split,
                        match_kind="digest",
                        scenario_id=scen_id,
                        family_id=fam_id,
                        score=1.0,
                        matched_field=field_name,
                        training_excerpt=_excerpt(candidate),
                        bench_excerpt=candidate.lower(),
                    )
                )

        # 2. Metin içi kimlik sızıntısı + tam/şablon/yakın ifade eşleşmesi.
        for field_name, text in _extract_texts(record):
            for token in _IDENTIFIER_TOKEN.findall(text):
                if token in index.scenario_ids:
                    split, fam_id = index.scenario_ids[token]
                    record_hit(
                        OverlapFinding(
                            record_index=rec_idx,
                            split=split,
                            match_kind="id",
                            scenario_id=token,
                            family_id=fam_id,
                            score=1.0,
                            matched_field=field_name,
                            training_excerpt=_excerpt(text),
                            bench_excerpt=token,
                        )
                    )
                elif token in index.family_ids:
                    split = index.family_ids[token]
                    record_hit(
                        OverlapFinding(
                            record_index=rec_idx,
                            split=split,
                            match_kind="family",
                            scenario_id=token,
                            family_id=token,
                            score=1.0,
                            matched_field=field_name,
                            training_excerpt=_excerpt(text),
                            bench_excerpt=token,
                        )
                    )

            norm = normalize_phrasing(text)
            if not norm:
                continue
            exact = index.exact_phrasings.get(norm)
            if exact is not None:
                record_hit(
                    OverlapFinding(
                        record_index=rec_idx,
                        split=exact.split,
                        match_kind="exact_phrasing",
                        scenario_id=exact.scenario_id,
                        family_id=exact.family_id,
                        score=1.0,
                        matched_field=field_name,
                        training_excerpt=_excerpt(text),
                        bench_excerpt=_excerpt(exact.raw_text),
                    )
                )
                continue

            rec_tokens = tuple(norm.split())
            rec_len = len(norm)
            matched_scenarios: set[str] = set()

            # Şablon iskeleti eşleşmesi: farklı tohumla açılmış aynı aile ifadesini yakalar.
            for tmpl in index.templates:
                static_len = len(tmpl.static_tokens)
                min_len = int(static_len * 0.75)
                max_len = static_len + tmpl.placeholder_count * 6 + 6
                if not (min_len <= len(rec_tokens) <= max_len):
                    continue
                matcher = difflib.SequenceMatcher(None, tmpl.static_tokens, rec_tokens)
                matched_count = sum(block.size for block in matcher.get_matching_blocks())
                ordered_recall = matched_count / static_len
                if ordered_recall >= threshold:
                    matched_scenarios.add(tmpl.scenario_id)
                    record_hit(
                        OverlapFinding(
                            record_index=rec_idx,
                            split=tmpl.split,
                            match_kind="template_phrasing",
                            scenario_id=tmpl.scenario_id,
                            family_id=tmpl.family_id,
                            score=round(ordered_recall, 4),
                            matched_field=field_name,
                            training_excerpt=_excerpt(text),
                            bench_excerpt=_excerpt(tmpl.raw_template),
                        )
                    )

            if rec_len < MIN_NEAR_CHARS or len(rec_tokens) < MIN_NEAR_TOKENS:
                continue
            for phrase in index.phrasings:
                if phrase.scenario_id in matched_scenarios:
                    continue
                bench_len = len(phrase.normalized)
                if bench_len < MIN_NEAR_CHARS or len(phrase.tokens) < MIN_NEAR_TOKENS:
                    continue
                upper_bound = (2.0 * min(rec_len, bench_len)) / (rec_len + bench_len)
                if upper_bound < threshold:
                    continue
                ratio = difflib.SequenceMatcher(None, norm, phrase.normalized).ratio()
                if ratio >= threshold:
                    matched_scenarios.add(phrase.scenario_id)
                    record_hit(
                        OverlapFinding(
                            record_index=rec_idx,
                            split=phrase.split,
                            match_kind="near_phrasing",
                            scenario_id=phrase.scenario_id,
                            family_id=phrase.family_id,
                            score=round(ratio, 4),
                            matched_field=field_name,
                            training_excerpt=_excerpt(text),
                            bench_excerpt=_excerpt(phrase.raw_text),
                        )
                    )
    return findings


def check_training_file(
    training_path: Path,
    *,
    heldout_paths: Sequence[Path] = (HELDOUT_SCENARIOS_PATH,),
    taze_paths: Sequence[Path] = (),
    seeds: Sequence[int] = (0,),
    threshold: float = DEFAULT_THRESHOLD,
) -> dict[str, Any]:
    """Eğitim dosyasını heldout/taze kümelerine karşı tarar ve yapısal rapor döndürür."""
    index = build_protected_index(
        heldout_paths=heldout_paths,
        taze_paths=taze_paths,
        seeds=seeds,
    )
    records = load_training_records(training_path)
    findings = check_training_records(records, index, threshold=threshold)
    return {
        "passed": len(findings) == 0,
        "training_path": str(training_path),
        "records_scanned": len(records),
        "protected_splits": list(index.splits),
        "protected_families": len(index.family_ids),
        "protected_scenarios": len(index.scenario_ids),
        "protected_digests": len(index.digests),
        "seeds": list(seeds),
        "threshold": threshold,
        "overlap_count": len(findings),
        "findings": [asdict(item) for item in findings],
    }


def _parse_seeds(raw: str) -> tuple[int, ...]:
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise ValueError("En az bir tohum belirtilmeli")
    return tuple(int(part) for part in parts)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "training_file",
        nargs="?",
        type=Path,
        help="Denetlenecek eğitim verisi dosyası (JSONL, JSON, YAML veya metin)",
    )
    parser.add_argument(
        "--heldout",
        action="append",
        type=Path,
        default=None,
        help="Heldout senaryo dosyası (varsayılan: bench/senaryolar_heldout.yaml)",
    )
    parser.add_argument(
        "--taze",
        action="append",
        type=Path,
        default=None,
        help="Taze senaryo dosyası (varsa bench/senaryolar_taze.yaml otomatik eklenir)",
    )
    parser.add_argument(
        "--tohum",
        default="0",
        help="Parametreli varyant açılımı için virgülle ayrılmış tohumlar (varsayılan: 0)",
    )
    parser.add_argument(
        "--esik",
        type=float,
        default=DEFAULT_THRESHOLD,
        help="Yakın ifade benzerlik eşiği (0..1, varsayılan: 0.85)",
    )
    parser.add_argument(
        "--rapor",
        type=Path,
        help="JSON raporunu ayrıca bu dosyaya yazar",
    )
    parser.add_argument(
        "--ozet-yaz",
        type=Path,
        help="Heldout/taze kimlik ve SHA-256 özet blok listesini bu dosyaya yazar",
    )
    args = parser.parse_args(arguments)

    training_file: Path | None = args.training_file
    if training_file is None and args.ozet_yaz is None:
        parser.error("Eğitim dosyası veya --ozet-yaz parametresi gerekli")

    heldout_paths: tuple[Path, ...] = (
        tuple(args.heldout) if args.heldout else (HELDOUT_SCENARIOS_PATH,)
    )
    taze_paths: tuple[Path, ...] = (
        tuple(args.taze)
        if args.taze
        else ((TAZE_SCENARIOS_PATH,) if TAZE_SCENARIOS_PATH.is_file() else ())
    )

    try:
        seeds = _parse_seeds(args.tohum)
        if args.ozet_yaz is not None:
            index = build_protected_index(
                heldout_paths=heldout_paths,
                taze_paths=taze_paths,
                seeds=seeds,
            )
            blocklist = export_blocklist(index)
            args.ozet_yaz.parent.mkdir(parents=True, exist_ok=True)
            args.ozet_yaz.write_text(
                json.dumps(blocklist, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            if training_file is None:
                print(json.dumps(blocklist, ensure_ascii=False, indent=2))
                return 0
        if training_file is None:
            return 0
        report = check_training_file(
            training_file,
            heldout_paths=heldout_paths,
            taze_paths=taze_paths,
            seeds=seeds,
            threshold=args.esik,
        )
    except (OSError, ValueError) as error:
        print(f"Eğitim çakışma denetimi tamamlanamadı: {error}", file=sys.stderr)
        return 2

    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.rapor is not None:
        args.rapor.parent.mkdir(parents=True, exist_ok=True)
        args.rapor.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    if not report["passed"]:
        print(
            f"Sızıntı tespit edildi: {report['overlap_count']} heldout/taze çakışması.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
