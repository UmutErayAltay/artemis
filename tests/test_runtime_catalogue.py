"""Çalışma zamanı metinlerinin İngilizce kataloğu (i18n/en/runtime*.json)."""

from __future__ import annotations

import ast
import json
import re
import string
from collections import Counter
from functools import cache
from pathlib import Path

from artemis import i18n
from artemis.i18n import catalog, translate_source

ROOT = Path(__file__).parents[1] / "artemis"
_FIELD = re.compile(r"\{\w+\}")


def _runtime() -> dict[str, str]:
    merged: dict[str, str] = {}
    for path in sorted((ROOT / "i18n" / "en").glob("runtime*.json")):
        merged.update(json.loads(path.read_text(encoding="utf-8")))
    return merged


def _fields(text: str) -> Counter[str]:
    return Counter(name for _, name, _, _ in string.Formatter().parse(text) if name is not None)


@cache
def _source_pieces() -> frozenset[str]:
    """Kaynaktaki metin sabitleri; f-string'ler ``{}`` yer tutuculu tek parça da olur."""
    pieces: set[str] = set()
    for path in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                pieces.add(node.value)
                pieces.add(_FIELD.sub("{}", node.value))
            elif isinstance(node, ast.JoinedStr):
                pieces.add(
                    "".join(
                        part.value if isinstance(part, ast.Constant) else "{}"
                        for part in node.values
                    )
                )
    # Tek harf/rakam her metni örter; yalnız noktalama tek karakterlik parça olabilir.
    return frozenset(p for p in pieces if len(p) > 1 or (p and not p.isalnum()))


def _in_source(key: str) -> bool:
    """Anahtar kaynakta aynen var ya da kaynak parçalarının art arda eklenmiş hali."""
    target = _FIELD.sub("{}", key)
    pieces = _source_pieces()
    longest = max(map(len, pieces))
    reached = {0}
    for start in range(len(target)):
        if start not in reached:
            continue
        for end in range(start + 1, min(len(target), start + longest) + 1):
            # "{}" kaynakta sabitle doldurulmuş ya da iç içe bir ifadenin yeri olabilir.
            if target[start:end] in pieces or target[start:end] == "{}":
                reached.add(end)
    return len(target) in reached


def test_placeholders_match() -> None:
    entries = _runtime()
    assert entries
    for key, value in entries.items():
        assert set(_fields(key)) == set(_fields(value)), key
        assert (key.count("{"), key.count("}")) == (value.count("{"), value.count("}")), key
    catalog()  # çakışan anahtar varsa yükleyici hata verir


def test_no_stale_keys() -> None:
    assert [key for key in _runtime() if not _in_source(key)] == []


def test_runtime_templates_do_not_shadow_each_other() -> None:
    """Dosya sırasında daha genel bir şablon, sonraki özel şablonu gölgelememeli."""
    templates = []
    for key, value in _runtime().items():
        if _fields(key):
            pattern = "".join(
                re.escape(literal) + (".+?" if name else "")
                for literal, name, _, _ in string.Formatter().parse(key)
            )
            templates.append((re.compile(pattern, re.DOTALL), key, value))
    entries = _runtime()
    shadowed = []
    for _, key, value in templates:
        sample = _FIELD.sub("X", key)
        if sample in entries:
            continue
        winner = next(v for pattern, _, v in templates if pattern.fullmatch(sample))
        if _FIELD.sub("X", winner) != _FIELD.sub("X", value):
            shadowed.append(key)
    assert shadowed == []


def test_exact_keys_translate_to_their_own_value() -> None:
    wrong = [k for k, v in _runtime().items() if not _fields(k) and translate_source(k, "en") != v]
    assert wrong == []


def test_every_runtime_template_survives_localize() -> None:
    """Çıkış sınırı gerçek katalogla her iletiyi kendi karşılığına çevirir (gölgeleme yok)."""
    catalogue = json.loads(
        (Path(i18n.__file__).parent / "en" / "runtime.json").read_text(encoding="utf-8")
    )
    i18n.set_language("en")
    try:
        wrong = []
        for source, english in catalogue.items():
            names = set(re.findall(r"\{(\w+)\}", source))
            values = {name: f"x{index}" for index, name in enumerate(sorted(names))}
            fixed = sum(map(str.isalpha, re.sub(r"\{[^}]*\}", "", source)))
            if fixed >= 8 and i18n.localize(source.format(**values)) != english.format(**values):
                wrong.append(source)
        assert not wrong
    finally:
        i18n.set_language("tr")
