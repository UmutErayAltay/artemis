"""Bilgisayar kipi: sözler metin modeline uğramadan ekrana gider, uyandırma sözcüğü istenmez."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_computer_session import DONE, YES
from test_computer_tool import env
from test_voice_core import _continuous, _say

from artemis.brain.agent_loop import AgentLoop
from artemis.channels.runner import CommandRunner
from artemis.channels.steering import Steering, is_command, read_command

ACT = (
    "One Piece sekmesini aç", "animeyi başlat", "tam ekrana al", "biraz aşağı kaydır",
    "sonraki bölüm", "videoyu durdur", "geri gel, sonra ayarları açar mısın?",
    "arama kutusuna tıkla",
)
NOISE = (
    "Nakama o mamoru tame ni tatakau", "ben de öyle düşünmüştüm aslında", "teşekkürler",
    "dün akşam arkadaşlarla oturduk uzun uzun konuştuk sonra eve gelip film açtık işte öyle",
)


@pytest.mark.parametrize("text", ACT)
def test_commands_go_to_the_screen_word_for_word(text: str) -> None:
    assert read_command(text, True) == ("act", text)
    assert is_command(text)
    assert read_command(text, False) is None


@pytest.mark.parametrize("text", NOISE)
def test_overheard_speech_is_not_a_command(text: str) -> None:
    assert not is_command(text)


@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("Bilgisayarı kontrol et.", ""),
        ("bilgisayarın kontrolünü al", ""),
        ("Kontrolü alır mısın?", ""),
        ("bilgisayar kipini aç", ""),
        ("Bilgisayarı kontrol et, One Piece sekmesini aç", "One Piece sekmesini aç"),
        ("Tamam, ekranı kontrol et ve İzle düğmesine bas", "İzle düğmesine bas"),
    ],
)
def test_opening_words(text: str, rest: str) -> None:
    assert read_command(text, False) == ("on", rest)


@pytest.mark.parametrize("text", ["kontrol listesini aç", "sürümü kontrol et"])
def test_other_uses_of_kontrol_do_not_open_the_mode(text: str) -> None:
    assert read_command(text, False) is None


def test_closing_stopping_and_questions() -> None:
    for text in ("bitti", "kontrolü bırak", "Tamam, bilgisayarı bırak.", "bilgisayar kipini kapat"):
        assert read_command(text, True) == ("off", ""), text
        assert is_command(text)
    for text in ("dur", "Hayır, dur!", "animeyi başlatma", "vazgeç"):
        assert read_command(text, True) == ("stop", ""), text
        assert is_command(text)
    assert read_command("saat kaç?", True) is None


class TextModel:
    calls = 0

    async def complete(self, *_: Any, **__: Any) -> Any:
        TextModel.calls += 1
        raise AssertionError("kip açıkken metin modeli çağrılmamalı")


def build(tmp_path: Path, **kwargs: Any) -> tuple[CommandRunner, Any, Any, list[bool]]:
    gate, context, host, _backend, vision = env(tmp_path, mode="auto", **kwargs)
    changes: list[bool] = []
    loop = AgentLoop(TextModel(), gate, context, lambda *_: False)  # type: ignore[arg-type]
    runner = CommandRunner(loop)
    runner.steering = Steering(loop, changes.append)
    return runner, host, vision, changes


async def test_each_command_is_one_screen_session_and_knows_the_previous(tmp_path: Path) -> None:
    runner, host, vision, changes = build(tmp_path, replies=(DONE, YES, DONE, YES))
    opened = await runner.run("bilgisayarı kontrol et")
    assert "Ne yapayım" in opened.text and host.sessions == 0 and changes == [True]
    first = await runner.run("One Piece sekmesini aç")
    second = await runner.run("animeyi başlat")
    assert first.text == second.text == "Tamam." and host.sessions == 2
    prompts = [str(m) for m in vision.seen]
    assert "Önceki komut" not in prompts[0]
    assert "animeyi başlat" in prompts[2]
    assert 'Önceki komut (bitti): "One Piece sekmesini aç"' in prompts[2]
    # Sonraki olağan tur ne yapıldığını görsün diye geçmişe yazılır.
    assert [m.content for m in runner.conversation.render().messages if m.role == "user"]
    closed = await runner.run("bitti")
    assert closed.text == "Bilgisayarı bıraktım." and changes == [True, False]


async def test_a_failed_check_is_not_reported_as_done(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path, replies=(DONE, "bozuk", "bozuk"))
    await runner.set_steering(True)
    result = await runner.run("animeyi başlat")
    assert result.text == "Yaptım ama ekranda doğrulayamadım."


async def test_tainted_or_unattended_text_never_steers(tmp_path: Path) -> None:
    runner, host, *_ = build(tmp_path)
    await runner.set_steering(True)
    for flags in ({"tainted": True}, {"unattended": True}):
        with pytest.raises(AssertionError, match="metin modeli"):
            await runner.run("animeyi başlat", **flags)
    assert host.sessions == 0


async def test_a_refused_start_does_not_touch_the_screen(tmp_path: Path) -> None:
    gate, context, host, *_ = env(tmp_path, mode="accept")
    loop = AgentLoop(TextModel(), gate, context, lambda *_: False)  # type: ignore[arg-type]
    runner = CommandRunner(loop)
    runner.steering = Steering(loop, lambda _on: None)
    await runner.set_steering(True)
    assert (await runner.run("animeyi başlat")).text != "Tamam."
    assert host.sessions == 0


async def test_interrupting_stops_the_step_and_durdur_means_stop(tmp_path: Path) -> None:
    runner, host, vision, _ = build(tmp_path, replies=(DONE, YES))
    await runner.set_steering(True)
    started = asyncio.Event()

    async def hang(*_: Any, **__: Any) -> Any:
        started.set()
        await asyncio.Event().wait()

    vision.complete = hang
    task = asyncio.create_task(runner.run("One Piece sekmesini aç"))
    await started.wait()
    runner.cancel_current()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await runner.run("durdur")).text == "Durdum." and host.sessions == 1
    assert runner.steering is not None and runner.steering.active


async def test_mode_closes_itself_when_nothing_is_said(tmp_path: Path) -> None:
    runner, _, _, changes = build(tmp_path)
    assert runner.steering is not None
    runner.steering._idle = 0.01
    await runner.set_steering(True)
    await asyncio.sleep(0.1)
    assert changes == [True, False] and not runner.steering.active


async def test_voice_needs_no_wake_word_only_while_the_mode_is_on() -> None:
    controller, runner, _, _ = _continuous(
        ["animeyi başlat", NOISE[0], "tam ekrana al", "Artemis saat kaç", "sesi aç"],
        continuous=False,
    )
    runner.steering = SimpleNamespace(active=True)
    try:
        for start in (50.0, 60.0, 70.0, 80.0):
            await _say(controller, start)
        assert runner.commands == ["animeyi başlat", "tam ekrana al", "saat kaç"]
        runner.steering.active = False
        await _say(controller, 90.0)
        assert len(runner.commands) == 3
    finally:
        await controller.close()


async def test_noise_does_not_cancel_a_running_step() -> None:
    controller, runner, _, _ = _continuous([NOISE[1]], continuous=False)
    runner.steering = SimpleNamespace(active=True)
    controller._active = asyncio.create_task(asyncio.sleep(30))
    try:
        await _say_without_settling(controller)
        assert runner.cancelled == 0 and not controller._active.done()
    finally:
        controller._active.cancel()
        await controller.close()


async def _say_without_settling(controller: Any) -> None:
    from artemis.channels.voice.contracts import AudioSegment

    await controller._handle_utterance(AudioSegment(b"\x00\x00", 50.0, 51.0))
