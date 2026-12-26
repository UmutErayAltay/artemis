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
    Asked,
    Steering,
    cancels_running,
    dictated,
    is_noise,
    needs_yes,
    read_command,
    read_opening,
    split_screen,
    split_steps,
)
from artemis.i18n import set_language
from artemis.tools.base import ToolResult

ACT = (
    "One Piece sekmesini aç", "animeyi başlat", "tam ekrana al", "biraz aşağı kaydır",
    "sonraki bölüm", "videoyu durdur", "geri gel, sonra ayarları açar mısın?",
    "arama kutusuna tıkla", "videoyu kapatabilir misin", "filmi izleyelim", "bölümü atlayalım",
    "One Piece sekmesini açabilir misin?", "şarkıyı çal", "sayfayı değiştir", "İzle'ye bas",
    "biraz geri", "sesi kıs", "sekmeyi kapat",
    "Brave'i 2. ekrana taşı", "Pet'i ikinci ekrana sürükler misin?", "2. ekranda aşağı kaydır",
    "Arama kutusuna One Piece yaz", "YouTube'da ara", "Arama kutusuna yaz: dondurma aç",
    "Ayşe'ye mesaj gönder", "annemi ara", "Ahmet'e geliyorum yaz", "tamam yaz ve gönder",
    "Ayşe'ye mesaj at", "Ahmet'e cevap ver",
)
NOISE = (
    "Bu kış çok soğuk", "Baş ağrısı çekiyorum", "Geç kaldık hadi gidelim dedi", "bir ara konuşuruz",
    "bu yaz tatile gidiyoruz", "sonraki hafta görüşürüz", "kapıyı aç dedi",
    # Geri alınamayan iş süren işi kesmez, önce sorulur.
    "yazdığımı sil", "siparişi onayla", "hemen abone ol", "sohbeti temizle", "hesaptan çık",
    "hesabımı kapat", "Google geçmişini temizle ve ara",
    "Nakama o mamoru tame ni tatakau", "ben de öyle düşünmüştüm aslında", "teşekkürler",
    "dün akşam arkadaşlarla oturduk uzun uzun konuştuk sonra eve gelip film açtık işte öyle",
)


@pytest.mark.parametrize("text", ACT)
def test_commands_go_to_the_screen_word_for_word(text: str) -> None:
    assert read_command(text, True) == ("act", text)
    assert not cancels_running(text)
    assert read_command(text, False) is None


@pytest.mark.parametrize("text", NOISE)
def test_overheard_speech_does_not_cancel_the_running_step(text: str) -> None:
    assert not cancels_running(text)


def test_only_empty_talk_is_dropped_and_risky_work_is_asked_first() -> None:
    for text in (
        "Thank you.", "www.fema.org", "şuan tamam", "Altyazı M.K.", "テスト です",
        "evet", "şimdi", "Okay, yeah.",
    ):
        assert is_noise(text) and not needs_yes(text), text
    for text in ("başlat animeyi", "Paint'e kedi çeler misin?", NOISE[0], "tamam aç"):
        assert not is_noise(text) and not needs_yes(text), text
    for text in (*NOISE[7:14], "delete this file"):
        assert needs_yes(text), text
    for text in ("Ayşe'ye mesaj gönder", "annemi ara", "tamam yaz ve gönder", "send the message"):
        assert not needs_yes(text), text
    for text in ("kabul ediyorum", "ödüyorum", "havale yap", "confirm the order"):
        assert needs_yes(text), text
    assert not needs_yes("hesap makinesini aç") and not is_noise("www.youtube.com'a git")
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
    assert ("taşınamadı" in result.text) if monitors == 2 else result.text == "Tamam."


async def test_a_step_after_a_later_opening_does_not_run_in_another_window(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    context = runner.loop.context
    context.settings = context.settings.model_copy(update={
        "applications": {"Brave": "C:/b.exe"},
        "computer_use": context.settings.computer_use.model_copy(update={"screen": 2}),
    })
    context.services["computer_backend"].monitors = lambda: [(0, 0, 9, 9)] * 2
    calls: list[str] = []

    async def dispatch(call: Any, *_: Any) -> ToolResult:
        calls.append(call.arguments.get("goal", call.name))
        moved = "ekrana al" not in calls[-1]
        return ToolResult(success=moved, status="ok" if moved else "error", message="taşınamadı")

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign]
    await runner.set_steering(True)
    result = await runner.run("videoyu durdur, sonra Brave'i aç, sonra ilk videoyu aç")
    assert calls == ["videoyu durdur", "open_application", "Brave'i 2. ekrana al"]
    assert result.text == '"Brave\'i aç" adımında kaldım, sonrasını yapmadım: taşınamadı'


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


@pytest.mark.parametrize("text", ["kontrol listesini aç", "sürümü kontrol et",
    "Kontrol sende değil", "Control sende değil", "Ctrl C'ye bas", "control panel",
    "Take over the meeting notes", "take control of the situation",
])
def test_other_uses_of_kontrol_do_not_open_the_mode(text: str) -> None:
    assert read_command(text, False) is None


def test_closing_stopping_and_questions() -> None:
    for text in ("bitti", "kontrolü bırak", "Tamam, bilgisayarı bırak.", "bilgisayar kipini kapat"):
        assert read_command(text, True) == ("off", ""), text
        assert cancels_running(text)
    for text in ("mesajı gönder, kapatma", "dur", "Hayır, dur!", "animeyi başlatma", "vazgeç",
                 "iptal", "iptal et", "işi iptal et", "hepsini iptal et", "işlemi durdur",
                 "cancel"):
        assert read_command(text, True) == ("stop", ""), text
        assert cancels_running(text)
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
        assert runner.commands == ["animeyi başlat", "yazdığımı sil", "başlat animeyi", "saat kaç"]
        assert not any("Artemis diyerek" in text for text in shown)
        runner.steering.active = False
        await _say(controller, 100.0)
        assert len(runner.commands) == 4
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


async def test_commands_wait_for_the_running_step_and_dur_stops_all() -> None:
    texts = [
        "animeyi başlat", "tam ekrana al", "geri gel", "Artemis", "aşağı kaydır", "sekmeyi kapat",
        "dur",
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
        assert order == ["animeyi başlat", "tam ekrana al"]
        gate.clear()
        # Esc ve Durdur görevi iptal etmez, yalnız turu bitirir: sıradaki yine başlamaz.
        controller._active = asyncio.create_task(asyncio.sleep(0.05))
        runner.stops = 0
        await _say_without_settling(controller)
        runner.stops = 1
        await controller._settle_active()
        assert len(order) == 2
        controller._active = asyncio.create_task(asyncio.sleep(30))
        for _ in range(4):  # "Artemis", iki komut, "dur"
            await _say_without_settling(controller)
        await controller._settle_active()
        assert order[2:] == ["dur"] and runner.cancelled == 1  # sıradaki de başlamadı
    finally:
        await controller.close()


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
    assert not cancels_running(text)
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
        assert runner.steering.unsure  # "Artemis" denmedi: riskli iş sayılır
    finally:
        await controller.close()


@pytest.mark.parametrize("text", [
    "Artemis, kontrol sende", "kontrol sen de.", "You have control.",
    # 2026-12-26 kayıtlarındaki yazımlar
    "Control sende", "Control sende.", "Ctrl Sender", "Ctrl sende", "kontrol sende kontrol",
    "Kontrolü sana veriyorum", "Control'ü al", "control modunu aç",
    "take control of the computer",
])
def test_the_short_sentence_opens_the_mode(text: str) -> None:
    assert read_command(text, False) == ("on", "")


@pytest.mark.parametrize("text", [
    "kontrol bende", "Tamam, kontrol bende.", "I have control", "I'm done", "give me control",
    "Control bende", "Ctrl bende.", "Kontrolü Buna Ver Kontrolü Bende", "kontrolü bana ver",
    "ctrl modundan çık", "control modunu kapat",
])
def test_the_short_sentence_closes_the_mode(text: str) -> None:
    assert read_command(text, True) == ("off", "") and cancels_running(text)
    assert read_command(text, False) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("cancel that", "stop"), ("wait a second", "stop"), ("don't play it", "stop"),
    ("can you open YouTube?", "act"), ("click don't save", "act"), ("what time is it?", None),
    ("are you there?", None), ("Don't worry about me", "act"),
])
def test_english_sentences(text: str, expected: str | None) -> None:
    command = read_command(text, True)
    assert (command and command[0]) == expected


def test_english_talk_cancels_only_with_the_english_interface() -> None:
    try:
        for text in ("open the door!", "wait", "don't play it", "Don't worry about me"):
            assert not cancels_running(text), text
        assert cancels_running("stop") and cancels_running("durdur")
        set_language("en")
        assert cancels_running("wait") and not cancels_running("open the One Piece tab")
    finally:
        set_language("tr")


@pytest.mark.parametrize(("text", "rest"), [
    ("Tamam, ikinci ekranda çalışmaya başlayalım.", ""),
    ("Şimdi birinci ekranda çalışmaya geç", ""),
    ("İkinci Ekranı Al ve İkinci Ekranda Çalışmaya Başla Ardından Videoya Başla", "Videoya Başla"),
    ("work on screen 2", ""), ("Switch to the second monitor and play the video", "play the video"),
])
def test_choosing_a_screen_keeps_the_rest_of_the_sentence(text: str, rest: str) -> None:
    said = split_screen(text)
    assert said is not None and said[1] == rest


@pytest.mark.parametrize("text", [
    "Brave'i ikinci ekrana al", "2. ekranda aşağı kaydır", "2. ekrana geçen pencereyi kapat",
])
def test_other_screen_words_are_not_a_screen_choice(text: str) -> None:
    assert split_screen(text) is None


@pytest.mark.parametrize(("text", "goal"), [
    ("Cloud'un Sohbetine Tamam Denedim İncele Yaz ve Gönder",
     "Cloud'un Sohbetine şu metni yaz: \"Tamam denedim incele\" ve gönder"),
    ("Type hello there in the Claude chat and send it",
     "Type this text in the Claude chat: \"hello there\" and send it"),
    *((text, text) for text in (
        "sohbete gir, merhaba yaz", "Claude sohbetine gir ve merhaba yaz",
        "Mesajı Ayşe'ye yaz", "Yazıyı büyük yaz",
    )),
    ("arama kutusuna One Piece yaz", "arama kutusuna One Piece yaz"),
])
def test_dictated_text_is_quoted(text: str, goal: str) -> None:
    assert dictated(text) == goal


async def test_work_that_cannot_be_undone_is_asked_once(tmp_path: Path) -> None:
    runner, host, _, _ = build(tmp_path, replies=(DONE, YES))
    await runner.set_steering(True)
    steering = runner.steering
    assert steering is not None
    for answer, sessions in (("hayır", 0), ("sonraki", 0), ("Evet.", 1)):
        steering.unsure = True
        asked = await runner.run("yazdığımı sil")
        assert asked.text == "Yapayım mı: yazdığımı sil?" and steering.answers("evet")
        if answer == "sonraki":
            continue
        await runner.run(answer)
        assert host.sessions == sessions and not steering.answers("evet")
    assert runner.loop.context.user_text == "yazdığımı sil"
    assert (await runner.run("evet")).text == "Seni dinliyorum." and host.sessions == 1


async def test_a_question_is_short_and_its_answer_continues_the_work(tmp_path: Path) -> None:
    ask = (
        '{"action": "ask_user", "text": "Hedefi anlayamadım. Metni göndereyim mi?", '
        '"reason": "belirsiz"}'
    )
    runner, host, vision, _ = build(tmp_path, replies=(ask, DONE, YES))
    await runner.set_steering(True)
    assert (await runner.run("One Piece sekmesini aç")).text == "Metni göndereyim mi?"
    await runner.run("ilkini")
    assert host.sessions == 2
    prompt = str(vision.seen[1])
    assert 'Sen sordun: "Metni göndereyim mi?" Kullanıcı: "ilkini"' in prompt
    assert "One Piece sekmesini aç. ilkini" in prompt


async def test_talk_that_is_not_a_command_gets_no_long_question(tmp_path: Path) -> None:
    ask = '{"action": "ask_user", "text": "Uzun uzun ne istediniz?", "reason": "belirsiz"}'
    runner, *_ = build(tmp_path, replies=(ask,))
    await runner.set_steering(True)
    assert (await runner.run("Klaudenin")).text == "Anlamadım, ne yapayım?"
    assert runner.steering is not None and not runner.steering.answers("evet")


@pytest.mark.parametrize("text", [
    "2. ekranda çalış, ardından siparişi onayla", "Kontrol sende, siparişi onayla", "havale yap",
    "buy it", "Faturayı öde", "Fotoğrafı paylaş", "Bu uygulamayı kaldır", "Sipariş ver",
])
async def test_risky_work_after_another_phrase_is_asked_too(tmp_path: Path, text: str) -> None:
    runner, host, _, _ = build(tmp_path)
    await runner.set_steering(True)
    assert runner.steering is not None
    runner.steering.unsure = True
    assert (await runner.run(text)).text == f"Yapayım mı: {text}?" and host.sessions == 0


async def test_models_leave_the_gpu_between_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    freed: list[bool] = []

    async def unload(_settings: object) -> None:
        freed.append(True)

    monkeypatch.setattr("artemis.channels.steering.unload_local_models", unload)
    monkeypatch.setattr("artemis.channels.steering.UNLOAD_AFTER_SECONDS", 0.05)
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    await runner.run("aşağı kaydır")
    assert runner.steering is not None and not freed
    runner.steering.pause()  # yeni komut geldi: model yüklü kalır
    await asyncio.sleep(0.1)
    assert not freed
    runner.steering.resume()
    await asyncio.sleep(0.1)
    assert freed == [True] and runner.steering.active
    runner.steering.pause()


async def test_speech_loads_the_local_model_before_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def load(_settings: object, name: str) -> None:
        calls.append(name)
        await asyncio.sleep(0.02)

    async def unload(_settings: object) -> None:
        calls.append("indi")

    monkeypatch.setattr("artemis.channels.steering.load_local_model", load)
    monkeypatch.setattr("artemis.channels.steering.unload_local_models", unload)
    monkeypatch.setattr("artemis.channels.steering.SPEECH_SECONDS", 0.05)
    monkeypatch.setattr("artemis.tools.plugins.computer.vision_models", lambda _s: ("vlm", "x"))
    runner, *_ = build(tmp_path)
    steering = runner.steering
    assert steering is not None
    steering.speech_started()
    assert steering._load is None  # kip kapalı: televizyon sesi model yüklemez
    await runner.set_steering(True)
    steering.pause()
    steering.speech_started()
    assert steering._load is None  # tur sürüyor: yüklü modelin boşaltma sayacı kurulmaz
    steering.resume()
    steering.speech_started()
    steering.speech_started()  # ilk yükleme sürerken ikincisi istenmez
    await asyncio.sleep(0.03)
    assert calls == ["vlm"]
    await asyncio.sleep(0.1)
    assert calls == ["vlm", "indi"]  # komut gelmedi
    steering.pause()


async def test_a_model_still_loading_when_the_mode_ends_is_freed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def load(_settings: object, name: str) -> None:
        await asyncio.sleep(0.03)
        calls.append("yüklendi")

    async def unload(_settings: object) -> None:
        calls.append("indi")

    monkeypatch.setattr("artemis.channels.steering.load_local_model", load)
    monkeypatch.setattr("artemis.channels.steering.unload_local_models", unload)
    monkeypatch.setattr("artemis.channels.steering.SPEECH_SECONDS", 0.0)
    monkeypatch.setattr("artemis.tools.plugins.computer.vision_models", lambda _s: ("vlm", "x"))
    runner, *_ = build(tmp_path)
    steering = runner.steering
    assert steering is not None
    await runner.set_steering(True)
    steering.speech_started()
    await asyncio.sleep(0.01)
    await runner.set_steering(False)
    await asyncio.sleep(0.1)
    assert calls[-2:] == ["yüklendi", "indi"]
    calls.clear()
    await runner.set_steering(True)
    steering.speech_started()  # kip açık: boşaltma yüklemenin bitmesini bekler
    await asyncio.sleep(0.1)
    assert calls == ["yüklendi", "indi"]
    steering.pause()


@pytest.mark.parametrize(("text", "parts"), [
    ("YouTube'da lofi ara, sonra ilk videoyu aç", ["YouTube'da lofi ara", "ilk videoyu aç"]),
    ("arama kutusuna lofi yaz, sonra ilk videoyu aç",
     ["arama kutusuna lofi yaz", "ilk videoyu aç"]),
    ("Videoyu durdur, ardından sekmeyi kapat, daha sonra Spotify'ı aç",
     ["Videoyu durdur", "sekmeyi kapat", "Spotify'ı aç"]),
    ("open YouTube then play the first video", ["open YouTube", "play the first video"]),
])
def test_a_long_request_is_split_into_steps(text: str, parts: list[str]) -> None:
    assert split_steps(text) == parts


@pytest.mark.parametrize("text", [
    "sonraki bölümü aç", "iki dakika sonra videoyu durdur", "videoyu aç 5 saniye sonra durdur",
    "sekmeyi açtıktan sonra videoyu başlat", "mesaj yaz eve gel sonra ışığı kapat",
    'Ayşe\'ye "sekmeyi aç sonra videoyu kapat" yaz', "Ayşe'ye mesaj yaz sonra gönder",
    "dosyayı aç, sonra onu sil", "type open the door then close the window",
    "open the file then delete it", "sohbete eve git sonra ışığı kapat yaz",
])
def test_unsure_requests_stay_whole(text: str) -> None:
    assert split_steps(text) == [text]


def _script(runner: CommandRunner, *results: ToolResult) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    left = list(results)

    async def dispatch(call: Any, context: Any, *_: Any) -> ToolResult:
        calls.append((call.arguments["goal"], context.user_text))
        return left.pop(0)

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign]
    return calls


OK = ToolResult(success=True, status="ok", message="oldu")


async def test_each_step_has_its_own_check_and_its_own_permission(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    calls = _script(runner, OK, OK)
    result = await runner.run("videoyu durdur, sonra sekmeyi kapat")
    # İzin kuralları `user_text`i okur: "kapat" izni ilk adıma geçmez.
    assert calls == [("videoyu durdur",) * 2, ("sekmeyi kapat",) * 2]
    assert result.text == "Tamam." and result.record is not None
    assert result.record.user_text == "videoyu durdur, sonra sekmeyi kapat"
    assert len(result.record.steps) == 4


async def test_an_unverified_step_stops_the_rest(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    failed = ToolResult(status="error", message="x", data={"reason": "done"})
    calls = _script(runner, OK, failed)
    result = await runner.run("videoyu durdur, sonra sekmeyi kapat, sonra Spotify'ı aç")
    assert len(calls) == 2
    assert result.text == (
        '"sekmeyi kapat" adımında kaldım, sonrasını yapmadım: '
        "Denedim ama olduğunu ekranda doğrulayamadım."
    )


async def test_the_rest_survives_a_second_question(tmp_path: Path) -> None:
    """"evet, dosyayı sil" riskli duyulup yeniden sorulunca bekleyen adım düşmez."""
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    assert runner.steering is not None
    asked = ToolResult(status="error", message="x", data={"question": "Hangi dosya?"})
    calls = _script(runner, asked, OK, OK)
    await runner.run("dosyayı seç, sonra pencereyi kapat")
    runner.steering.unsure = True
    assert "Yapayım mı" in (await runner.run("evet, dosyayı sil")).text
    assert (await runner.run("evet")).text == "Tamam."
    assert [goal for goal, _ in calls][-1] == "pencereyi kapat" and len(calls) == 3


async def test_a_timed_out_step_says_what_was_left(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)

    async def dispatch(*_: Any) -> ToolResult:
        raise TimeoutError

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign]
    result = await runner.run("videoyu durdur, sonra sekmeyi kapat")
    assert result.stop_reason == "timeout" and "sonrasını yapmadım" in result.text


async def test_the_rest_waits_for_the_answer(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    asked = ToolResult(status="error", message="x", data={"question": "Hangi sekme?"})
    calls = _script(runner, asked, OK, OK, OK)
    assert "Hangi sekme?" in (await runner.run("sekmeyi kapat, sonra videoyu durdur")).text
    assert (await runner.run("evet")).text == "Tamam."
    assert [goal for goal, _ in calls] == ["sekmeyi kapat", "sekmeyi kapat", "videoyu durdur"]
    calls.clear()
    await runner.run("aşağı kaydır")
    assert [goal for goal, _ in calls] == ["aşağı kaydır"]  # bekleyen iş geri gelmez


async def test_noise_and_new_commands_are_not_answers(tmp_path: Path) -> None:
    runner, host, _, _ = build(tmp_path)
    await runner.set_steering(True)
    steering = runner.steering
    assert steering is not None
    steering._asked = Asked("One Piece sekmesini aç", "Hangisi?", monotonic() + 60)
    assert (await runner.run("Altyazı M.K.")).text == "Seni dinliyorum." and host.sessions == 0
    assert steering.answers("evet") and not steering.answers("Altyazı M.K.")
    assert steering._read("evet, gönder") == ("act", "One Piece sekmesini aç. evet, gönder")
    steering._asked = Asked("One Piece sekmesini aç", "Hangisi?", monotonic() + 60)
    assert steering._read("open YouTube") == ("act", "open YouTube")
    assert not steering.answers("evet")


async def test_the_other_screen_is_counted_from_where_the_work_is(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    services, states = runner.loop.context.services, []
    services["computer_backend"].monitors = lambda: [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
    services["desktop_state"] = lambda *state: states.append(state)
    await runner.set_steering(True)
    services["computer_screen"][:] = [2]  # "Brave'i 2. ekrana al" dendi
    await runner.run("diğer ekrana geç")
    assert states == [("computer_screen", "1")]
