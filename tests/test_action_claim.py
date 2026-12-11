"""Araç çalışmadan "başladı/açtım" iddiası: bir düzeltme şansı, sonra dürüst not (2026-12-09)."""

from pathlib import Path

import pytest

from artemis.brain.agent_loop import (
    ACTION_CLAIM_CHECK_MESSAGE,
    UNDONE_ACTION_NOTE,
    unbacked_action_claim,
)
from artemis.brain.models import Completion, ToolCall
from tests.test_memory_hint import _loop


@pytest.mark.parametrize(
    ("answer", "user", "succeeded", "flagged"),
    [
        ("Araştırma başladı, bitince haber veririm.", "Anadolu'yu araştır", [], True),
        ("Notepad'i açtım.", "notepad aç", [], True),
        ("Mesajı gönderdim.", "mesajı gönder", [], True),
        ("Notepad'i açtım.", "notepad aç", ["open_application"], False),
        ("Evet, araştırma az önce başladı.", "araştırma başladı mı?", [], False),
        ("Uygulama açılamadı.", "notepad aç", [], False),
        ("Henüz başlatmadım; konuyu netleştirelim.", "araştır", [], False),
        ("Merhaba, nasıl yardımcı olabilirim?", "merhaba", [], False),
    ],
)
def test_unbacked_action_claim(
    answer: str, user: str, succeeded: list[str], flagged: bool
) -> None:
    assert unbacked_action_claim(answer, succeeded, user) is flagged


async def test_claim_without_tool_gets_one_retry_then_honest_answer(tmp_path: Path) -> None:
    loop, provider = _loop(
        tmp_path,
        [
            Completion(content="Araştırma başladı."),
            Completion(content="Özür dilerim, araştırmayı başlatmadım."),
        ],
    )
    result = await loop.run("Anadolu tarihini araştır")
    assert result.text == "Özür dilerim, araştırmayı başlatmadım."
    assert provider.requests[1][-1].content == ACTION_CLAIM_CHECK_MESSAGE


async def test_repeated_claim_gets_undone_note(tmp_path: Path) -> None:
    loop, _ = _loop(
        tmp_path,
        [Completion(content="Araştırma başladı."), Completion(content="Araştırma başladı.")],
    )
    result = await loop.run("Anadolu tarihini araştır")
    assert result.text.endswith(UNDONE_ACTION_NOTE)


async def test_claim_after_successful_tool_is_left_alone(tmp_path: Path) -> None:
    call = ToolCall(id="c1", name="list_files", arguments={})
    loop, provider = _loop(
        tmp_path, [Completion(tool_calls=[call]), Completion(content="Klasörü taşıdım.")]
    )
    result = await loop.run("dosyaları listele")
    assert result.text == "Klasörü taşıdım." and len(provider.requests) == 2
