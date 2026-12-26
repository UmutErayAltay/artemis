"""2026-12-24 sesli denemesi: ekran işi neden başlamadı, neden yanlış ya da yarım bitti."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_computer_fullscreen import Browser, click
from test_computer_uia import DONE, YES, Env

from artemis.brain.light_mode import LightState, forced_screen_call, keep_own_words
from artemis.brain.models import Completion, ToolCall
from artemis.brain.screen_question import asked_screen_call, screen_question_due
from artemis.brain.strict_rules import wants_playback
from artemis.computer.windows import media_playing
from artemis.config.settings import ComputerUseConfig, EndpointConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.tools.base import ToolContext

FULL = "One Piece animesini başlatıp tam ekrana alır mısın?"
MISHEARD = "bu revide açık olan One Piece animesini açıp, animiyi başlatıp tam ekrana alır mısın?"
PLAY = "animeyi başlatır mısın?"
FAILED_APP = [
    SimpleNamespace(
        tool_calls=[ToolCall(id="1", name="open_application", arguments={"name": "One Piece"})]
    ),
    SimpleNamespace(result=SimpleNamespace(success=False, status="error")),
]


def turn(text: str, steps: list[Any] | None = None) -> Any:
    return SimpleNamespace(
        text=text, route={}, light=LightState(groups=["screen_computer"], names=None),
        record_steps=steps or [], denied=set(), remaining=lambda: 30.0,
        state=SimpleNamespace(tainted=False, history_external=False, turn_id="t"),
    )


def test_tam_ekrana_alir_misin_is_a_request() -> None:
    state = turn(FULL, FAILED_APP)
    (call,) = forced_screen_call(state.light, FULL, {"computer_use"}, state)
    assert call.arguments == {"goal": FULL}


def test_asking_to_use_the_browser_does_not_end_page_work() -> None:
    answer = "One Piece için uygulama bulamadım. Tarayıcıda açayım mı?"
    assert screen_question_due(turn(MISHEARD, FAILED_APP), MISHEARD, answer)
    for other in ("Bulamadım. Emin misin?", "Bulamadım. Kime göndereyim?"):
        assert not screen_question_due(turn(MISHEARD, FAILED_APP), MISHEARD, other), other
    # Başarısız adım yoksa modelin sorusu kullanıcıya kalır; yıkıcı işte de kod başlatmaz.
    assert not screen_question_due(turn(MISHEARD), MISHEARD, answer)
    destructive = "sitedeki hesabımı sil"
    assert not screen_question_due(turn(destructive, FAILED_APP), destructive, answer)


def settings(tmp_path: Path, base_url: str) -> Settings:
    return Settings(
        workspace=tmp_path, state_dir=tmp_path / "s", audit_path=tmp_path / "a.jsonl",
        models={"m": ModelConfig(
            provider="openai_compatible", model="artemis-4b:latest", endpoint="ollama",
            context_window=6144, input_per_million=0, output_per_million=0,
        )},
        endpoints={"ollama": EndpointConfig(base_url=base_url)},
        primary_model="m", computer_use=ComputerUseConfig(enabled=True, model="m"),
    )


@pytest.mark.parametrize(
    ("base_url", "asked"),
    [("http://127.0.0.1:11434/v1", True), ("http://127.0.0.1:8317/v1", False)],
)
async def test_question_reaches_ollama_added_as_an_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_url: str, asked: bool
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def post(url: str, payload: dict[str, Any], *_: Any, **__: Any) -> dict[str, Any]:
        sent.append((url, payload))
        return {"done": True, "message": {"content": "evet"}, "prompt_eval_count": 1,
                "eval_count": 1}

    monkeypatch.setattr("artemis.brain.providers._post", post)
    config = settings(tmp_path, base_url)
    context = ToolContext(tmp_path, config, AuditLog(config.audit_path))
    done = Completion(content="Açtım.", model="artemis-4b:latest")
    calls = await asked_screen_call(None, turn(MISHEARD), done, context)  # type: ignore[arg-type]
    assert [c.arguments for c in calls] == ([{"goal": MISHEARD}] if asked else [])
    if asked:
        ((url, payload),) = sent
        assert url == "http://127.0.0.1:11434/api/chat"
        assert payload["think"] is False and payload["options"]["num_predict"] == 4
        # Yanıt yedek modelden geldiyse sorulmaz.
        other = done.model_copy(update={"model": "bulut"})
        assert await asked_screen_call(None, turn(MISHEARD), other, context) == []  # type: ignore[arg-type]


def test_first_goal_is_the_users_own_sentence() -> None:
    def goal(text: str, steps: list[Any] | None = None) -> str:
        state = turn(text, steps)
        made = Completion(tool_calls=[
            ToolCall(id="1", name="computer_use", arguments={"goal": "Anime oynatıcısını aç"})
        ])
        kept = keep_own_words(state.light, text, state, made)
        return str(kept.tool_calls[0].arguments["goal"])

    assert goal(PLAY) == PLAY
    assert goal("onu başlat, anime sekmesini aç") == "Anime oynatıcısını aç"  # önceki söze bağlı
    read = [SimpleNamespace(tool_calls=[ToolCall(id="0", name="clipboard_read", arguments={})])]
    assert goal(PLAY, read) == "Anime oynatıcısını aç"  # hedef okunan değeri taşıyor olabilir
    earlier = [SimpleNamespace(tool_calls=[ToolCall(id="0", name="computer_use", arguments={})])]
    assert goal(PLAY, earlier) == "Anime oynatıcısını aç"  # ikinci deneme modelindir


@pytest.mark.parametrize(
    ("goal", "plays"),
    [
        ("animeyi başlat", True), ("One Piece animesini başlatıp tam ekrana al", True),
        ("videoyu oynat", True), ("video oynatmayı durdur", False),
        ("video oynatıcıyı kapat", False), ("başlatılan videoyu kapat", False),
        ("Google Play'de film ara", False), ("video player ayarlarını aç", False),
    ],
)
def test_only_a_request_to_play_expects_a_playing_video(goal: str, plays: bool) -> None:
    assert wants_playback(goal) is plays


class Player(Browser):
    """Video yalnız "Oynat" düğmesine basılınca oynar."""

    playing: bool | None = False

    def click(self, *args: Any, **kwargs: Any) -> None:
        super().click(*args, **kwargs)
        self.playing = True

    def media_playing(self, *, wait: float = 4.0) -> bool | None:
        return self.playing


async def test_done_before_the_video_plays_is_sent_back_once() -> None:
    env = Env(DONE, click(2), DONE, DONE, YES, backend=Player())
    result = await env.run("One Piece animesini başlatıp tam ekrana al")
    assert result.verified is True
    kinds = [str(c[0]) for c in env.backend.calls]
    assert kinds.index("click") < next(i for i, k in enumerate(kinds) if "key" in k)


async def test_a_video_that_never_starts_is_not_reported_as_started() -> None:
    class Dead(Player):
        def click(self, *args: Any, **kwargs: Any) -> None:
            Browser.click(self, *args, **kwargs)

    env = Env(DONE, click(2), DONE, backend=Dead())
    result = await env.run("animeyi başlat")
    assert result.verified is False and "video oynamıyor" in result.evidence


async def test_unreadable_media_state_leaves_the_decision_to_the_model() -> None:
    backend = Player()
    backend.playing = None
    assert (await Env(DONE, YES, backend=backend).run("animeyi başlat")).verified is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows medya oturumu")
def test_media_playing_reads_the_script_answer() -> None:
    def runner(out: str, code: int = 0) -> Any:
        return lambda *_a, **_k: SimpleNamespace(returncode=code, stdout=out)

    assert media_playing(runner("playing\r\n")) is True
    assert media_playing(runner("idle\r\n")) is False
    assert media_playing(runner("", 1)) is None

