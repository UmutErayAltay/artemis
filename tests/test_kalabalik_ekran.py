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


async def test_forced_steps_score_wrong_actions_as_wrong() -> None:
    from artemis.brain.models import Completion
    from bench.yerel_olc import steps

    class Wrong:
        async def complete(self, *_a: object, **_k: object) -> Completion:
            return Completion(content='{"type":"click_element","element":1,"reason":"x"}')

    class Right:
        """Sohbet adını listeden bulur; 'done' adımında doğru yolu bilmez."""

        async def complete(self, messages: list, *_a: object, **_k: object) -> Completion:
            lines = messages[-1].content.splitlines()
            line = next(x for x in lines if x.startswith("[") and f'"{who}"' in x)
            number = line[1 : line.index("]")]
            return Completion(
                content=f'{{"type":"click_element","element":{number},"reason":"x"}}'
            )

    scenario = next(s for s in build_scenarios(seeds=(1,)) if s.family == "kal_sohbet_ad")
    who = scenario.plan[0][1].removeprefix("s_")
    assert not any(row["ok"] for row in await steps(scenario, Wrong(), "uia", 8192))
    assert [row["ok"] for row in await steps(scenario, Right(), "uia", 8192)] == [True, False]


def test_real_life_registry_cannot_reach_the_machine() -> None:
    from bench.gercek_hayat import _REAL, _registry

    registry = _registry()
    for definition in registry.definitions():
        tool = registry.get(definition.name)
        assert tool is not None
        if definition.name not in _REAL:
            assert type(tool).execute.__name__ == "closed", definition.name
