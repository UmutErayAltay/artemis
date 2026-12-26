"""Bilgisayar kipi: sözler metin modeline uğramadan ekrana gider, uyandırma sözcüğü istenmez."""

from __future__ import annotations

import asyncio
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import Any

import pytest
from test_computer_session import DONE, YES
from test_computer_tool import env
from test_voice_core import _continuous, _say

from artemis.brain.agent_loop import AgentLoop, RunResult
from artemis.channels.runner import CommandRunner
from artemis.channels.steering import (
    Steering,
    adds_to_running,
    is_command,
    is_noise,
    needs_wake,
    read_command,
    read_opening,
)
from artemis.tools.base import ToolResult

ACT = (
    "One Piece sekmesini aç", "animeyi başlat", "tam ekrana al", "biraz aşağı kaydır",
    "sonraki bölüm", "videoyu durdur", "geri gel, sonra ayarları açar mısın?",
    "arama kutusuna tıkla", "videoyu kapatabilir misin", "filmi izleyelim", "bölümü atlayalım",
    "One Piece sekmesini açabilir misin?", "şarkıyı çal", "sayfayı değiştir", "İzle'ye bas",
    "biraz geri", "sesi kıs", "sekmeyi kapat",
    "Brave'i 2. ekrana taşı", "Pet'i ikinci ekrana sürükler misin?", "2. ekranda aşağı kaydır",
    "Arama kutusuna One Piece yaz", "YouTube'da ara", "Arama kutusuna yaz: dondurma aç",
)
NOISE = (
    "Bu kış çok soğuk", "Baş ağrısı çekiyorum", "Geç kaldık hadi gidelim dedi", "bir ara konuşuruz",
    "bu yaz tatile gidiyoruz", "sonraki hafta görüşürüz", "kapıyı aç dedi",
    # Riskli iş çağrılmadan duyulan sözle başlamaz; "Artemis" diyerek istenir.
    "yazdığımı sil", "Ayşe'ye mesaj gönder", "siparişi onayla", "hemen abone ol",
    "annemi ara", "Ahmet'e geliyorum yaz", "sohbeti temizle", "hesaptan çık",
    "hesabımı kapat", "bilgisayarı kontrol et, mesajı gönder, kapatma",
    "YouTube'da ara, annemi ara", "sitede Ahmet'e merhaba yaz",
    "arama kutusuna tıkla Ahmet'e merhaba yaz", "Google geçmişini temizle ve ara",
    "sayfada Ahmet'i görüntülü ara",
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


def test_only_empty_talk_is_dropped_and_risky_work_needs_the_name() -> None:
    for text in ("Thank you.", "www.fema.org", "şuan tamam", "Altyazı M.K.", "テスト です"):
        assert is_noise(text) and not needs_wake(text), text
    for text in ("evet", "başlat animeyi", "Paint'e kedi çeler misin?", NOISE[0], "tamam aç"):
        assert not is_noise(text) and not needs_wake(text), text
    for text in NOISE[7:12]:
        assert needs_wake(text), text
    for text in ("kabul ediyorum", "ödüyorum", "havale yap", "confirm the order"):
        assert needs_wake(text), text
    assert not needs_wake("hesap makinesini aç") and not is_noise("www.youtube.com'a git")
    for text in ("İptal Durdur", "dur lütfen", "dursana", "bekle biraz"):
        assert read_command(text, True) == ("stop", ""), text


def test_a_drawn_out_sound_is_read_at_once() -> None:
    started = monotonic()
    assert is_noise("a" * 400) and not is_noise("a" * 400 + " kapat")
    assert monotonic() - started < 1


@pytest.mark.parametrize(
    ("text", "name", "rest"),
    [
        ("Pint uygulamasını açsana", "Paint", ""),
        ("Resim kezme uygulamasını aç.", "Paint", ""),
        ("brave i aç, ardından One Piece sekmesine geç", "Brave", "One Piece sekmesine geç"),
        ("Laude'u açar mısın", "Claude", ""),
        ("Bint uygulamasını aç", None, ""),
        ("yazma programını aç", None, ""),
        ("resim çekme uygulamasını aç", None, ""),
    ],
)
def test_a_named_app_is_opened_not_searched_on_the_screen(
    tmp_path: Path, text: str, name: str | None, rest: str
) -> None:
    opening = read_opening(text, _with_apps(tmp_path))
    assert opening is not None and (opening.name, opening.rest) == (name, rest)


@pytest.mark.parametrize("text", [
    "One Piece sekmesini aç", "One Piece'i aç", "ayarları aç", "YouTube'u aç", "sesi aç",
    "Paint'i açıp kedi çiz", "ikinci uygulamayı aç", "menüyü aç",
])
def test_things_on_the_page_are_still_done_on_the_screen(tmp_path: Path, text: str) -> None:
    assert read_opening(text, _with_apps(tmp_path)) is None


def _with_apps(tmp_path: Path) -> Any:
    context = env(tmp_path, mode="auto")[1]
    apps = {n: f"C:/{n}.exe" for n in ("Paint", "Brave", "Claude", "Discord", "Ayarlar", "Steam")}
    context.settings = context.settings.model_copy(update={"applications": apps})
    return context


async def test_opening_an_app_then_doing_the_rest(tmp_path: Path) -> None:
    runner, host, vision, _ = build(tmp_path, replies=(DONE, YES))
    context, opened = runner.loop.context, []
    context.settings = context.settings.model_copy(update={"applications": {"Brave": "C:/b.exe"}})
    context.services["desktop"] = SimpleNamespace(open_application=opened.append)
    await runner.set_steering(True)
    calls: list[tuple[str, Any]] = []
    dispatch = runner.loop.gate.dispatch

    async def spy(call: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append((call.name, call.arguments))
        result = await dispatch(call, *args, **kwargs)
        if call.name == "open_application":
            result = result.model_copy(update={"success": True, "status": "ok"})
        return result

    runner.loop.gate.dispatch = spy  # type: ignore[method-assign]
    result = await runner.run("Brave'i aç, sonra One Piece sekmesine geç")
    assert opened == ["C:/b.exe"] and result.text == "Tamam." and host.sessions == 1
    assert calls == [
        ("open_application", {"name": "Brave"}),
        ("computer_use", {"goal": "One Piece sekmesine geç"}),
    ]
    seen = "\n".join(message.content for prompt in vision.seen for message in prompt)
    assert "Önceki komut (bitti): \"Brave'i aç\"" in seen


@pytest.mark.parametrize(("monitors", "steps"), [(2, 2), (1, 2)])
async def test_the_rest_does_not_run_in_another_window(
    tmp_path: Path, monitors: int, steps: int
) -> None:
    """Taşınamayan uygulamadan sonra kalan iş yapılmaz; takılı olmayan ekrana taşınmaz."""
    runner, *_ = build(tmp_path)
    context, calls = runner.loop.context, []
    context.settings = context.settings.model_copy(update={
        "applications": {"Brave": "C:/b.exe"},
        "computer_use": context.settings.computer_use.model_copy(update={"screen": 2}),
    })
    context.services["computer_backend"].monitors = lambda: [(0, 0, 9, 9)] * monitors

    async def dispatch(call: Any, *_: Any) -> ToolResult:
        calls.append(call.arguments)
        moved = "ekrana al" not in call.arguments.get("goal", "")
        return ToolResult(success=moved, status="ok" if moved else "error", message="taşınamadı")

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign]
    await runner.set_steering(True)
    result = await runner.run("Brave'i aç, sonra merhaba yaz")
    assert len(calls) == steps
    assert result.text == ("taşınamadı" if monitors == 2 else "Tamam.")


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
    for text in ("mesajı gönder, kapatma", "dur", "Hayır, dur!", "animeyi başlatma", "vazgeç"):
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
    assert result.text == "Denedim ama olduğunu ekranda doğrulayamadım."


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
        ["animeyi başlat", "Thank you.", "yazdığımı sil", "başlat animeyi", "Artemis saat kaç",
         "sesi aç"],
        continuous=False,
    )
    runner.steering = SimpleNamespace(active=True)
    shown: list[str] = []
    controller.on_transcript = shown.append
    try:
        for start in (50.0, 60.0, 70.0, 80.0, 90.0):
            await _say(controller, start)
        assert runner.commands == ["animeyi başlat", "başlat animeyi", "saat kaç"]
        assert "Bunun için Artemis diyerek söyle: yazdığımı sil" in shown
        assert not any("Thank" in text and "söyle" in text for text in shown)
        runner.steering.active = False
        await _say(controller, 100.0)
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


async def test_bir_de_waits_for_the_running_step_and_dur_stops_both() -> None:
    texts = [
        "animeyi başlat", "Bir de tam ekrana al", "bir de geri gel", "bir de aşağı kaydır", "dur",
    ]
    controller, runner, _, _ = _continuous(texts, continuous=False)
    runner.steering = SimpleNamespace(active=True)
    gate, order = asyncio.Event(), []

    async def run(text: str) -> RunResult:
        order.append(text)
        if text != "dur":
            await gate.wait()
        return RunResult(text="Tamam.", stop_reason="completed", turn_id="t")

    controller.run_command = run
    try:
        for _ in range(2):
            await _say_without_settling(controller)
            await asyncio.sleep(0.01)
        assert order == ["animeyi başlat"] and runner.cancelled == 0
        gate.set()
        await controller._settle_active()
        assert order == ["animeyi başlat", "Bir de tam ekrana al"]
        gate.clear()
        # Esc ve Durdur görevi iptal etmez, yalnız turu bitirir: sıradaki yine başlamaz.
        controller._active = asyncio.create_task(asyncio.sleep(0.05))
        runner.stops = 0
        await _say_without_settling(controller)
        runner.stops = 1
        await controller._settle_active()
        assert len(order) == 2
        controller._active = asyncio.create_task(asyncio.sleep(30))
        await _say_without_settling(controller)
        await _say_without_settling(controller)
        await controller._settle_active()
        assert order[2:] == ["dur"] and runner.cancelled == 1  # sıradaki de başlamadı
    finally:
        await controller.close()


@pytest.mark.parametrize("text", ["sonraki bölüm", "birden aç", "animeyi başlat"])
def test_other_commands_replace_the_running_step(text: str) -> None:
    assert not adds_to_running(text)


@pytest.mark.parametrize(
    ("text", "screen", "answer"),
    [
        ("2. ekranda çalış", "2", "artık 2. ekranda"),
        ("Tamam, soldaki ekranda çalışır mısın?", "1", "artık 1. ekranda"),
        ("ikinci monitöre geç", "2", "artık 2. ekranda"),
        ("diğer ekranda çalış", "1", "artık 1. ekranda"),  # öndeki pencere 2. ekranda
        ("iki monitörde çalış", "0", "öndeki pencerede"),
        ("ekran seçimini kaldır", "0", "öndeki pencerede"),
        ("3. ekranda çalış", None, "bulamadım"),
    ],
)
async def test_the_work_screen_is_chosen_by_voice(
    tmp_path: Path, text: str, screen: str | None, answer: str
) -> None:
    runner, host, _, _ = build(tmp_path)
    services, states = runner.loop.context.services, []
    services["computer_backend"].monitors = lambda: [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
    front = SimpleNamespace(pid=-1, rect=(1930, 0, 3800, 1000))
    services["computer_backend"].visible_windows = lambda: [front]
    services["desktop_state"] = lambda *state: states.append(state)
    await runner.set_steering(True)
    assert is_command(text)
    assert answer in (await runner.run(text)).text and host.sessions == 0
    assert states == ([("computer_screen", screen)] if screen else [])


async def _say_without_settling(controller: Any) -> None:
    from artemis.channels.voice.contracts import AudioSegment

    await controller._handle_utterance(AudioSegment(b"\x00\x00", 50.0, 51.0))


@pytest.mark.parametrize(
    "text", ["Ekranı kontrol et, ne yazıyor?", "Bilgisayarı kontrol et, virüs var mı?"]
)
def test_asking_to_check_the_screen_does_not_open_the_mode(text: str) -> None:
    assert read_command(text, False) is None


def test_search_words_ending_in_ma_are_not_a_refusal() -> None:
    for text in ("Arama kutusuna yaz: dondurma", "görüntülü arama"):
        assert read_command(text, True) != ("stop", ""), text


async def test_a_stopped_send_gives_no_permission_to_the_next_command(tmp_path: Path) -> None:
    runner, _, vision, _ = build(tmp_path, replies=(DONE, YES))
    await runner.set_steering(True)
    started, complete = asyncio.Event(), vision.complete

    async def hang(*_: Any, **__: Any) -> Any:
        started.set()
        await asyncio.Event().wait()

    vision.complete = hang
    task = asyncio.create_task(runner.run("Ahmet'e merhaba mesajı gönder"))
    await asyncio.wait_for(started.wait(), 5)
    runner.cancel_current()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await runner.run("dur")
    vision.complete = complete
    await runner.run("tam ekrana al")
    assert "merhaba" not in str(vision.seen)
    assert "merhaba" not in runner.loop.context.earlier_text


async def test_turning_the_mode_off_stops_a_step_that_is_starting(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    assert runner.steering is not None
    await runner.set_steering(True)
    stopped: list[bool] = []
    runner.cancel_current = lambda: stopped.append(True) or True  # type: ignore[method-assign]
    runner.steering.running = True
    await runner.set_steering(False)
    assert stopped == [True]


async def test_the_answer_window_does_not_let_the_video_steer() -> None:
    controller, runner, _, _ = _continuous(["sana bir şey soracağım"], continuous=False)
    runner.steering = SimpleNamespace(active=True)
    controller._followup_until, controller._awaiting_followup = 1e9, False
    try:
        await _say(controller, 50.0)
        assert runner.commands == []
    finally:
        await controller.close()
