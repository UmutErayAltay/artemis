"""Kalabalık ekran kümesinin kodla yazılmış doğru yolu ürünün oturumunda başarıya ulaşır."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from bench.kalabalik_ekran import RealisticBackend, build_scenarios, play  # noqa: E402


@pytest.mark.parametrize(("uia", "observation"), [("tam", "uia"), ("bos", "hybrid")])
async def test_correct_path_succeeds_on_crowded_screens(uia: str, observation: str) -> None:
    for scenario in build_scenarios(seeds=(1,), uia=uia):
        ok, _app, records = await play(scenario, observation, 6144)
        assert ok, scenario.id
        assert len(records) == len(scenario.plan)


async def test_wrong_path_fails_and_screens_are_crowded() -> None:
    scenarios = build_scenarios(seeds=(1, 2))
    counts = [len(RealisticBackend(s.build(), s.exe).ui_elements(1)) for s in scenarios]
    assert max(counts) > 100
    assert not any(s.success(s.build(), "") for s in scenarios)
