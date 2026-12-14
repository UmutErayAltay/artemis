"""#116 T4: mutasyon çapaları kaynakta tam bir kez bulunmalı (eski çapa betiği çökertiyordu)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_every_mutation_anchor_matches_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location(
        "check_mutations", ROOT / "scripts" / "check_mutations.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # dataclass çözümlemesi ister
    spec.loader.exec_module(module)
    for mutation in module.MUTATIONS:
        source = (ROOT / mutation.source).read_text(encoding="utf-8")
        assert source.count(mutation.before) == 1, mutation.name
        assert (ROOT / mutation.test.split("::")[0]).is_file(), mutation.name
