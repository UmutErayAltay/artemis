"""İngilizce kipte istemler, dürüstlük kontrolleri ve araştırma raporu."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from artemis.brain import prompts_en
from artemis.brain.agent_loop import unbacked_action_claim
from artemis.brain.light_mode import LIGHT_SYSTEM_PROMPT, LightState, light_head
from artemis.brain.models import Completion
from artemis.i18n import set_language
from tests.test_memory_hint import _loop
from tests.test_research import Env, scripted, search_call


@pytest.fixture
def english() -> Iterator[None]:
    """İngilizce kipi kur; test bitince Türkçeye dön."""
    set_language("en")
    try:
        yield
    finally:
        set_language("tr")


@pytest.mark.usefixtures("english")
def test_light_head_english() -> None:
    head = light_head(LightState(groups=["files"], names=None))
    assert head.startswith("You are Artemis, a personal desktop assistant for Windows.")
    assert head.startswith(prompts_en.LIGHT_SYSTEM_PROMPT)
    assert "File job plan" in head
    assert not any(char in head for char in "ğışçöüİ")


def test_light_head_turkish_unchanged() -> None:
    set_language("tr")
    head = light_head(LightState(groups=["files"], names=None))
    assert head.startswith(LIGHT_SYSTEM_PROMPT)
    assert "Dosya işi planı" in head


@pytest.mark.usefixtures("english")
def test_unbacked_action_claim_english() -> None:
    assert unbacked_action_claim("I couldn't open it.", [], "open notepad") is False
    assert unbacked_action_claim("Research started.", [], "Research started?") is False
    assert unbacked_action_claim("I started the research.", [], "start research") is True


@pytest.mark.usefixtures("english")
async def test_agent_loop_english_retries_unbacked_claim(tmp_path: Path) -> None:
    loop, provider = _loop(
        tmp_path,
        [
            Completion(content="I started the research."),
            Completion(content="I started the research."),
        ],
    )
    result = await loop.run("research Anatolian history")
    assert provider.requests[0][0].content.startswith("You are Artemis")
    assert provider.requests[1][-1].content == prompts_en.ACTION_CLAIM_CHECK_MESSAGE
    assert result.text.endswith(prompts_en.UNDONE_ACTION_NOTE)


@pytest.mark.usefixtures("english")
async def test_agent_loop_english_question_is_not_flagged(tmp_path: Path) -> None:
    loop, provider = _loop(tmp_path, [Completion(content="Research started.")])
    result = await loop.run("Research started?")
    assert result.text == "Research started."
    assert len(provider.requests) == 1


@pytest.mark.usefixtures("english")
async def test_research_job_english(tmp_path: Path) -> None:
    provider = scripted(
        search_call("a", 1),
        search_call("b", 2),
        Completion(content="Findings here."),
    )
    env = Env(tmp_path, provider)
    started = await env.call("research_start", topic="Anatolian history")
    assert started.success
    job = env.wait()
    assert job["status"] == "done"
    assert job["summary"].startswith("Report ready")
    report = env.jobs.report_path(str(job["id"])).read_text(encoding="utf-8")
    assert "Findings here." in report
    assert "## Sources" in report
    assert "## Kaynaklar" not in report
    system = provider.requests[0][0].content
    assert system.startswith("You are a research assistant.")
    assert "## Summary" in system


async def test_research_job_turkish_regression(tmp_path: Path) -> None:
    set_language("tr")
    provider = scripted(search_call("a", 1), Completion(content="Bulgular burada."))
    env = Env(tmp_path, provider)
    started = await env.call("research_start", topic="Anadolu tarihi")
    assert started.success
    job = env.wait()
    assert job["status"] == "done"
    assert job["summary"].startswith("Rapor hazır")
    report = env.jobs.report_path(str(job["id"])).read_text(encoding="utf-8")
    assert "Bulgular burada." in report
    assert "## Kaynaklar" in report
    assert "## Sources" not in report
    assert provider.requests[0][0].content.startswith("Sen bir araştırma yardımcısısın.")
