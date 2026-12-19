from types import SimpleNamespace

import pytest

from artemis.brain.agent_loop import RunResult
from artemis.brain.models import Completion
from artemis.brain.step_runner import plan_steps, run_steps


class _Provider:
    def __init__(self, content: str) -> None:
        self.content = content

    async def complete(self, messages, tools, *, timeout, stream=None) -> Completion:
        return Completion(content=self.content)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"adimlar": ["a", " b "]}', ["a", "b"]),
        ('{"adimlar": ["tek"]}', []),
        ("sohbet", []),
        ('{"adimlar": "ab"}', []),
    ],
)
async def test_plan_steps(content: str, expected: list[str]) -> None:
    assert await plan_steps(_Provider(content), "x", timeout=1) == expected


async def test_run_steps_carries_taint_and_stops_on_failure() -> None:
    seen: list[tuple[str, bool]] = []

    async def run(text: str, *, tainted: bool) -> RunResult:
        seen.append((text, tainted))
        reason = "max_steps" if text == "b" else "completed"
        result = RunResult(text=text, stop_reason=reason, turn_id=text)
        return result.model_copy(update={"record": SimpleNamespace(tainted=True, steps=())})

    results = await run_steps(run, ["a", "b", "c"])

    assert seen == [("a", False), ("b", True)]
    assert [item.stop_reason for item in results] == ["completed", "max_steps"]
