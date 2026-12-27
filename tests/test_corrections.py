"""Düzeltmelerden öğrenme (ADR 0108): ne öğrenilir, ne asla öğrenilmez."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from test_steering import build

from artemis.channels import corrections as module
from artemis.channels.corrections import MAX_PAIRS, Corrections
from artemis.channels.steering import _command_word, _correction_guard
from artemis.memory.protect import PlainProtector
from artemis.safety.audit import AuditLog
from artemis.tools.base import ToolResult

WRONG, RIGHT = "Laude sekmesine geç", "Claude sekmesine geç"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    return now


def make(tmp_path: Path, **kwargs: object) -> Corrections:
    return Corrections(
        tmp_path, AuditLog(tmp_path / "audit.jsonl"), PlainProtector(),
        guard=_correction_guard, command_word=_command_word, **kwargs,  # type: ignore[arg-type]
    )


def say(store: Corrections, text: str, ok: bool) -> str:
    used = store.apply(text)
    store.finish(ok)
    return used


def teach(store: Corrections, wrong: str = WRONG, right: str = RIGHT, times: int = 2) -> None:
    for _ in range(times):
        say(store, wrong, False)
        say(store, right, True)
        store.forget()


def test_learned_only_after_two_and_survives_restart(tmp_path: Path) -> None:
    store = make(tmp_path)
    teach(store, times=1)
    assert store.apply(WRONG) == WRONG and store.count == 0
    teach(store, times=1)
    assert store.count == 1 and store.apply(WRONG) == RIGHT
    again = make(tmp_path)
    assert again.apply("Laude'u aç") == "Claude'u aç"
    assert again.apply("Laudecik sekmesine geç") == "Laudecik sekmesine geç"
    events = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "correction_learned" in events and "correction_applied" in events
    assert "sekmesine" not in events


def test_time_limit_and_failed_second_command(tmp_path: Path, clock: list[float]) -> None:
    store = make(tmp_path)
    for _ in range(2):
        say(store, WRONG, False)
        clock[0] += 31
        say(store, RIGHT, True)
        say(store, WRONG, False)
        say(store, RIGHT, False)
        store.forget()
        say(store, WRONG, True)  # ilk komut başarılıysa düzeltme değildir
        say(store, RIGHT, True)
        store.forget()
    assert not store.path.exists()


@pytest.mark.parametrize(("wrong", "right"), [
    ("videoyu durdur", "videoyu durdurma"),  # olumsuzluk
    ("videoyu açın lütfen", "videoyu atın lütfen"),  # fiil
    ("videoyu kapatıyor musun", "videoyu kapattırıyor musun"),
    ("video degil aç", "video değıl aç"),
    ("yutup not aç", "yutup nota aç"),
    ("bölüm yedi aç", "bölüm yeni aç"),  # sayı
    ("1080p videoyu aç", "1080i videoyu aç"),
    ("yedinc videoyu aç", "yedinci videoyu aç"),  # sıra
    ("sonuncu videoyu evet aç", "sonuncu videoyu evit aç"),
    ("Laude hesabımı sil", "Claude hesabımı sil"),  # needs_yes
    ("Laude siparişi onayla", "Claude siparişi onayla"),
    ("Laude'a mesaj gönder", "Claude'a mesaj gönder"),  # alıcı değişmez
    ('"Laude" sekmesine geç', '"Claude" sekmesine geç'),  # tırnak
    ("Claude sohbetine Laude geldi yaz", "Claude sohbetine Claude geldi yaz"),
    ("arama kutusuna Laude yaz", "arama kutusuna Claude yaz"),
    ("Spotify sekmesine geç", "Claude sekmesine geç"),  # benzemiyor
    ("Laude", "Claude"),  # ortak sözcük yok
    ("Laude adlı sekmeye geç", "Claude adlı sayfaya geç"),  # iki ayrı fark
    ("ışık videosunu aç", "isik videosunu aç"),  # yalnız yazım
])
def test_never_learned(tmp_path: Path, wrong: str, right: str) -> None:
    store = make(tmp_path)
    teach(store, wrong, right)
    assert not store.path.exists()


def test_turkish_letters_and_word_groups(tmp_path: Path) -> None:
    store = make(tmp_path)
    teach(store, "İnstagran sekmesine geç", "Instagram sekmesine geç")
    assert store.apply("INSTAGRAN sekmesine geç") == "Instagram sekmesine geç"
    teach(store, "yu tub sekmesine geç", "YouTube sekmesine geç")
    assert store.apply("yu tub'u aç") == "YouTube'u aç"
    teach(store, "Isparta yazısını aç", "Ispartam yazısını aç")  # "yazı" yazdırma değildir
    assert store.apply("ısparta yazısını aç") == "Ispartam yazısını aç"


@pytest.mark.parametrize(("wrong", "right"), [
    (WRONG, "Laudes sekmesine geç"),  # aynı duyulan, başka anlam
    (RIGHT, WRONG),  # tersine düzeltme
])
def test_one_contradiction_drops_the_pair(tmp_path: Path, wrong: str, right: str) -> None:
    store = make(tmp_path)
    teach(store)
    teach(store, wrong, right, times=1)
    assert store.count == 0 and store.apply(WRONG) == WRONG


def test_repeating_a_failed_replacement_tries_the_original(tmp_path: Path) -> None:
    store = make(tmp_path)
    teach(store)
    assert say(store, WRONG, False) == RIGHT
    assert say(store, WRONG, True) == WRONG
    assert store.count == 0 and store.apply(WRONG) == WRONG


def test_a_replacement_that_changes_a_safety_result_is_refused(tmp_path: Path) -> None:
    # Dosyaya elle girmiş çift bile zararsız sözü riskli (ya da durdurma) yapamaz.
    pairs = [
        {"heard": "laude", "meant": "sil", "seen": 9},
        {"heard": "hesabim", "meant": "hesabımı temizle", "seen": 9},
        {"heard": "durbin", "meant": "dur", "seen": 9},
        {"heard": "claud", "meant": "gönder", "seen": 9},
    ]
    (tmp_path / "corrections.json").write_text(json.dumps(pairs), encoding="utf-8")
    store = make(tmp_path)
    for text in ("Laude sekmesine geç", "hesabım sayfası", "durbin", "claud videosunu aç"):
        assert store.apply(text) == text


def test_guard_and_verdict_protect_without_the_word_list(tmp_path: Path) -> None:
    """Sözcük koruması aşılsa da güvenlik sonucu değişen değiştirme yapılmaz."""
    pairs = [{"heard": "laude", "meant": "temizle", "seen": 9}]
    (tmp_path / "corrections.json").write_text(json.dumps(pairs), encoding="utf-8")
    store = Corrections(
        tmp_path, AuditLog(tmp_path / "audit.jsonl"), PlainProtector(),
        guard=_correction_guard, command_word=lambda _: False,
    )
    assert store.apply("geçmişi Laude") == "geçmişi Laude"
    store._guard = lambda text: ("kısa",) if "Laude" in text else ("uzun",)
    assert store.apply("Laude sekmesine geç") == "Laude sekmesine geç"


def test_corrupt_file_is_logged_once_and_kept_until_clear(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "corrections.json"
    path.write_text("{bozuk", encoding="utf-8")
    store = make(tmp_path)
    with caplog.at_level(logging.WARNING):
        teach(store)
    assert path.read_text(encoding="utf-8") == "{bozuk" and len(caplog.records) == 1
    store.clear()
    assert not path.exists()
    teach(store)
    assert store.count == 1


def test_cap_and_disabled(tmp_path: Path) -> None:
    store = make(tmp_path)
    teach(store)
    for index in range(MAX_PAIRS + 20):
        store._record(f"kelime{index}", "kelimeler")
    assert len(store._pairs()) == MAX_PAIRS and store.count == 1  # doğrulanmış çift kalır
    off = make(tmp_path / "off", enabled=False)
    teach(off)
    assert not off.path.exists()


async def test_learning_through_steering(tmp_path: Path) -> None:
    runner, *_ = build(tmp_path)
    context = runner.loop.context
    context.settings = context.settings.model_copy(update={"state_dir": tmp_path / "state"})
    assert runner.steering is not None
    runner.steering.corrections = make(tmp_path / "state")
    goals: list[tuple[str, str]] = []

    async def dispatch(call: object, ctx: object, *_: object) -> ToolResult:
        goal = call.arguments["goal"]  # type: ignore[attr-defined]
        goals.append((goal, ctx.user_text))  # type: ignore[attr-defined]
        ok = goal.startswith("Claude")
        return ToolResult(success=ok, status="ok" if ok else "error", message="bulamadım")

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign]
    await runner.set_steering(True)
    for text in (WRONG, RIGHT, "dur", WRONG, RIGHT):
        await runner.run(text)
    result = await runner.run(WRONG)
    assert result.text == "Claude anladım. Tamam." and goals[-1] == (RIGHT, RIGHT)


@pytest.mark.parametrize("text", [
    "Selim'i kapat", "close Selim", "quit Selim", "Selim'i sonlandır", "Selim'i engelle",
    "block Selim", "Selim'i arşivle", "Selim'i gruptan çıkar", "Selim'i engelle ve ayarları aç",
    "Selim'i engelleyip ayarları aç", "Selim sohbetini aç", "open the chat with Selim",
    "Selim'i engelle, ayarları aç", "open settings and block Selim",
    "Selim'i kapat ayarları aç", "Selim'i engelle ayarları aç", "open settings close Selim",
    "Selim'i engelle! Ayarları aç", "Selim'i sustur\nayarları aç", "Selim'i engelle aç",
    "Selim'i gruptan çıkar ayarları aç", "open settings - remove Selim",
    "Selim silme ekranını aç", "Selim ödeme sayfasını aç",
])
def test_only_going_somewhere_is_ever_rewritten(text: str) -> None:
    assert _correction_guard(text) is None


@pytest.mark.parametrize("text", [
    "Laude'u aç", "LAUDE'U AÇ", "Laude sekmesine geçer misin", "open Laude", "switch to Laude",
])
def test_navigation_can_be_corrected(text: str) -> None:
    assert _correction_guard(text) is not None


def test_repeating_the_words_undoes_a_wrong_lesson(tmp_path: Path) -> None:
    """Yanlış ada giden komut başarılı biter; kullanıcı aynı sözü yineleyince çift düşer."""
    store = make(tmp_path)
    teach(store)
    assert say(store, WRONG, True) == RIGHT
    assert say(store, WRONG, True) == WRONG
    store.forget()
    assert store.apply(WRONG) == WRONG and store.count == 0


async def test_an_answer_is_never_rewritten(tmp_path: Path) -> None:
    from time import monotonic

    from artemis.channels.steering import Asked

    runner, *_ = build(tmp_path)
    await runner.set_steering(True)
    steering = runner.steering
    assert steering is not None
    teach(steering.corrections)
    seen: list[str] = []

    async def dispatch(call: object, context: object, *_: object) -> ToolResult:
        seen.append(context.user_text)  # type: ignore[attr-defined]
        return ToolResult(success=True, status="ok", message="oldu")

    runner.loop.gate.dispatch = dispatch  # type: ignore[method-assign, assignment]
    steering._asked = Asked("Ayşe'ye mesaj gönder", "Hangisinden?", monotonic() + 60)
    await runner.run("evet Laude'u aç")
    assert seen and "Laude" in seen[0] and "Claude" not in seen[0]
    result = await runner.run(WRONG)
    assert seen[-1] == RIGHT and result.text == "Claude anladım. Tamam."
