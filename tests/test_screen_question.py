"""Yerel modele sorulan "bu iş pencerenin içinde mi?" sorusu ve kesin engelleri."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.brain.agent_loop import AgentLoop
from artemis.brain.errors import ProviderError
from artemis.brain.light_mode import LightState
from artemis.brain.models import Completion, ToolCall
from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS
from artemis.brain.screen_question import QUESTION_PROMPT, screen_question_due
from artemis.config.settings import ComputerUseConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate
from artemis.tools.base import ToolContext, ToolResult
from artemis.tools.registry import discover_tools

REQUEST = "whatsappta ayşeye geliyorum yaz"  # hiçbir kalıba uymaz


class LocalModel:
    """Soruya `reply`, diğer her adıma `answer` ile yanıt veren yerel model."""

    def __init__(self, reply: str | Exception, answer: str = "Yazdım.", local: bool = True) -> None:
        self.reply, self.answer, self.local = reply, answer, local
        self.options: list[dict[str, Any] | None] = []

    async def complete(self, messages: list[Any], tools: list[Any], **_: Any) -> Completion:
        if messages[0].content != QUESTION_PROMPT:
            return Completion(content=self.answer, local_model=self.local)
        assert not tools
        self.options.append(OLLAMA_CALL_OPTIONS.get())
        if isinstance(self.reply, Exception):
            raise self.reply
        return Completion(content=self.reply, local_model=True)


async def goals(
    tmp_path: Path, model: LocalModel, text: str = REQUEST, *, enabled: bool = True, **run: Any
) -> list[str]:
    """Turu çalıştırır; onaya sunulan `computer_use` hedefleri döner (hepsi reddedilir)."""
    settings = Settings(
        workspace=tmp_path, state_dir=tmp_path / "state", audit_path=tmp_path / "audit.jsonl",
        models={
            name: ModelConfig(
                provider="ollama", model=name, input_per_million=0, output_per_million=0,
            )
            for name in ("m", "v")
        },
        primary_model="m",
        computer_use=ComputerUseConfig(enabled=enabled, model="v", mode="accept"),
    )
    context = ToolContext(
        workspace=tmp_path, settings=settings, audit=AuditLog(settings.audit_path)
    )
    asked: list[str] = []

    def approve(name: str, arguments: dict[str, Any]) -> bool:
        assert name == "computer_use"
        asked.append(arguments["goal"])
        return False

    await AgentLoop(model, SafetyGate(discover_tools()), context, approve).run(text, **run)
    return asked


async def test_yes_starts_the_screen_work_once_through_the_gate(tmp_path: Path) -> None:
    model = LocalModel("evet")
    assert await goals(tmp_path, model) == [REQUEST]
    # Düşünme açık kalırsa kısa yanıt boş döner (2026-12-24).
    assert model.options == [{"num_predict": 4, "think": False}]
    assert OLLAMA_CALL_OPTIONS.get() is None


@pytest.mark.parametrize("reply", ["hayır", "", "emin değilim", ProviderError("kapalı")])
async def test_anything_but_yes_starts_nothing(tmp_path: Path, reply: str | Exception) -> None:
    model = LocalModel(reply)
    assert await goals(tmp_path, model) == []
    assert len(model.options) == 1


async def test_question_needs_a_local_model_the_tool_and_a_clean_turn(tmp_path: Path) -> None:
    cloud = LocalModel("evet", local=False)
    disabled, tainted = LocalModel("evet"), LocalModel("evet")
    assert await goals(tmp_path, cloud) == []
    assert await goals(tmp_path, disabled, enabled=False) == []
    assert await goals(tmp_path, tainted, tainted=True) == []
    assert not (cloud.options or disabled.options or tainted.options)


@pytest.mark.parametrize("answer", [
    "Mesajı göndermeden önce onaylıyor musun?", "Mesajı göndereyim mi?", "Kime yazayım?",
    "Mesajı göndermemi istiyor musunuz?", "Alıcı Ayşe Yılmaz, doğru kişi bu mu?",
])
async def test_model_asking_for_consent_is_not_overridden(tmp_path: Path, answer: str) -> None:
    model = LocalModel("evet", answer=answer)
    assert await goals(tmp_path, model) == []
    assert not model.options


def due(
    text: str, *steps: Any, denied: bool = False, retried: str = "", external: bool = False
) -> bool:
    turn = SimpleNamespace(
        text=text, light=LightState(groups=[], names=None, retried_text=retried),
        record_steps=list(steps),
        denied={"x"} if denied else set(), route={},
        state=SimpleNamespace(tainted=True, history_external=external),
    )
    return screen_question_due(turn, retried or text, "Tamam.")  # type: ignore[arg-type]


@pytest.mark.parametrize("text", [
    "animeyi başlatma", "Sakın sekmeyi açma", "ANİMEYİ BAŞLATMAN GEREKMİYOR",
    "mesaji gonderme lutfen",
    "animeyi başlatayım mı", "sekmeyi açtın mı", "neden sekmeyi kapattın", "vazgeçtim, yazma",
    "sohbete girmeni istemiyorum", "bunu yazmana gerek yok", "sekmeyi açma dedim",
    "ayşeye yaz: geliyorum. boş ver, vazgeçtim", "sekmeye nasıl tıklarım", "şu sohbeti sil",
    "don't click the login button", "do not send the message",
])
def test_declined_requests_are_never_asked(text: str) -> None:
    assert not due(text)


@pytest.mark.parametrize("text", [
    REQUEST, "arama kutusuna kahve yaz", "mesaj yazma alanına tıkla", "çalma listemi aç",
    "ayşe ile sohbeti açıp yaz: yarın geç kalma.",
])
def test_requests_that_only_look_negative_are_asked(text: str) -> None:
    assert due(text)


def step(name: str, success: bool = True, **arguments: Any) -> list[Any]:
    call = ToolCall(id="c", name=name, arguments=arguments)
    result = ToolResult(success=success, status="ok" if success else "error", message="")
    return [SimpleNamespace(tool_calls=[call]), SimpleNamespace(result=result)]


def test_earlier_steps_decide_whether_the_work_is_still_open() -> None:
    opened = step("open_application", application="WhatsApp")
    assert due(REQUEST, *opened)
    assert not due("whatsappı aç", *opened)
    assert not due("Netflix'i başlatır mısın", *step("open_url", url="https://www.netflix.com"))
    assert not due(REQUEST, *step("open_application", False, application="WhatsApp"))
    assert not due(REQUEST, *opened, *step("media_control", action="play"))
    assert not due(REQUEST, *opened, denied=True)
    # Pencere başlıkları turu lekeler ama soruya girmez: iş yine sorulur.
    assert due(REQUEST, *step("window_list"), *step("window_control", action="focus"))


async def test_asking_which_player_does_not_stop_the_question(tmp_path: Path) -> None:
    model = LocalModel("evet", answer="Hangi oynatıcı? Spotify mı, YouTube mu?")
    assert await goals(tmp_path, model) == [REQUEST]


def test_a_retry_looks_at_what_the_user_says_now() -> None:
    assert due("tekrar dene", retried=REQUEST)
    assert not due("tekrar deneme", retried=REQUEST)
    assert not due("bir daha yapma sakın", retried=REQUEST)
    # Geçmişte dış içerik varsa önceki metin kullanıcının sözü olmayabilir.
    assert not due("tekrar dene", retried=REQUEST, external=True)


def test_unfinished_screen_work_is_not_reported_as_done() -> None:
    from artemis.brain.light_mode import needs_completion_check, screen_task_unverified

    light = LightState(groups=["screen_computer"], names=None, screen_forced=True)
    assert screen_task_unverified(light, REQUEST, "Mesajı yazdım.", [])
    assert not screen_task_unverified(light, REQUEST, "Mesajı yazdım.", ["computer_use"])
    # Durdurulan iş için model yeniden `computer_use` çağırmaya itilmez.
    assert not needs_completion_check(
        light, REQUEST, "Mesajı yazdım.", calls=1, succeeded_tools=[], incomplete_file_op=False,
        denied=False, streamed=False, has_steps_left=True,
    )
