"""Hafif kip konuşma geçmişi gösterim kuralları (ADR 0100) ve güvenlik değişmezleri."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest

from artemis.brain import prompts_en
from artemis.brain.agent_loop import AgentLoop
from artemis.brain.conversation import (
    HISTORY_PREFIX,
    HISTORY_SUFFIX,
    LIGHT_FACT_PREFIX,
    LIGHT_NO_ACTION_LINE,
    LIGHT_OUTCOME_DENIED,
    LIGHT_OUTCOME_FAILED,
    LIGHT_OUTCOME_OK,
    LIGHT_OUTCOME_SENT,
    LIGHT_RETRY_NOTICE,
    ConversationContext,
    ToolExchange,
    TurnRecord,
    _render_turn,
)
from artemis.brain.fake import ScriptedProvider
from artemis.brain.models import Completion, Message, ToolCall
from artemis.brain.providers import _chat_messages, _cloud_messages
from artemis.channels.runner import CommandRunner
from artemis.config.settings import ModelConfig, Settings
from artemis.i18n import set_language
from artemis.memory.store import MemoryStore
from artemis.safety.audit import AuditLog
from artemis.safety.gate import HISTORY_TAINT_NOTICE, SafetyGate
from artemis.tools.base import ToolContext, ToolResult
from artemis.tools.registry import discover_tools


@pytest.fixture(autouse=True)
def _restore_language() -> Iterator[None]:
    set_language("tr")
    try:
        yield
    finally:
        set_language("tr")


def _say(content: str) -> Completion:
    return Completion(content=content)


def _call(call_id: str, tool_name: str, **arguments: Any) -> Completion:
    return Completion(tool_calls=[ToolCall(id=call_id, name=tool_name, arguments=arguments)])


def _local_model(*, light_mode: bool | None = None) -> ModelConfig:
    return ModelConfig(
        provider="ollama",
        model="artemis-4b:latest",
        input_per_million=Decimal("0"),
        output_per_million=Decimal("0"),
        context_window=6144,
        light_mode=light_mode,
    )


def _cloud_model(*, light_mode: bool | None = None) -> ModelConfig:
    return ModelConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        input_per_million=Decimal("3"),
        output_per_million=Decimal("15"),
        context_window=200000,
        light_mode=light_mode,
    )


class _FakeDesktop:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def open_application(self, executable: str) -> None:
        self.opened.append(executable)

    def open_document(self, executable: str, document: str) -> None:
        self.opened.append(executable)

    def close_application(self, executable: str) -> bool:
        return True


def _assert_paired(messages: list[Message]) -> None:
    """Her araç sonucu önceki bir asistan çağrısına, her çağrı bir sonuca bağlı olmalı."""
    open_calls: set[str] = set()
    for message in messages:
        if message.role == "assistant":
            open_calls.update(item.id for item in message.tool_calls)
        elif message.role == "tool":
            assert message.tool_call_id in open_calls
            open_calls.discard(message.tool_call_id)
    assert not open_calls


def _tool_turn(
    turn_id: str,
    user_text: str,
    calls_and_results: list[tuple[str, str, ToolResult]],
    answer: str,
    *,
    tainted: bool = False,
    private: bool = False,
    assistant_prose: str = "",
) -> TurnRecord:
    tool_calls = [ToolCall(id=cid, name=name, arguments={}) for cid, name, _ in calls_and_results]
    steps: list[Message | ToolExchange] = [
        Message(role="assistant", content=assistant_prose, tool_calls=tool_calls, private=private),
        *(
            ToolExchange(call_id=cid, result=result, private=private)
            for cid, _, result in calls_and_results
        ),
    ]
    return TurnRecord(
        turn_id=turn_id,
        user_text=user_text,
        steps=tuple(steps),
        answer=answer,
        answer_private=private,
        tainted=tainted,
    )


def _no_tool_turn(
    turn_id: str,
    user_text: str,
    answer: str,
    *,
    private: bool = False,
    tainted: bool = False,
) -> TurnRecord:
    return TurnRecord(
        turn_id=turn_id,
        user_text=user_text,
        steps=(),
        answer=answer,
        answer_private=private,
        tainted=tainted,
    )


def _build_runner(
    tmp_path: Path,
    provider: ScriptedProvider,
    *,
    model: ModelConfig | None = None,
    hard_model: ModelConfig | None = None,
    approve_answer: bool = False,
    store: MemoryStore | None = None,
    **settings_overrides: Any,
) -> tuple[CommandRunner, Path, list[dict[str, Any]], list[str]]:
    desktop = tmp_path / "desktop"
    trash = tmp_path / "trash"
    desktop.mkdir(parents=True, exist_ok=True)
    trash.mkdir(parents=True, exist_ok=True)
    models: dict[str, ModelConfig] = {}
    if model is not None:
        models["primary"] = model
    if hard_model is not None:
        models["hard"] = hard_model
    settings = Settings(
        workspace=desktop,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        models=models,
        primary_model="primary" if model is not None else "",
        hard_model="hard" if hard_model is not None else None,
        **settings_overrides,
    )
    gate = SafetyGate(discover_tools())
    approvals: list[dict[str, Any]] = []
    searches: list[str] = []

    def approve(tool_name: str, arguments: dict[str, Any]) -> bool:
        approvals.append(
            {"tool": tool_name, "arguments": dict(arguments), "notice": gate.pending_notice}
        )
        return approve_answer

    async def fake_search(query: str) -> list[dict[str, str]]:
        searches.append(query)
        return []

    context = ToolContext(
        workspace=desktop,
        settings=settings,
        audit=AuditLog(settings.audit_path),
        services={
            "trash": lambda path: path.rename(trash / path.name),
            "web_search": fake_search,
            "desktop": _FakeDesktop(),
        },
    )
    conv = ConversationContext(settings.context_turns, settings.context_token_budget, store=store)
    runner = CommandRunner(AgentLoop(provider, gate, context, approve), conv)
    return runner, desktop, approvals, searches


# ------------------------------------------------------------------ Kural 1: araçlı turlar


@pytest.mark.parametrize(
    ("status", "success", "expected_label", "expect_retry"),
    [
        ("ok", True, LIGHT_OUTCOME_OK, False),
        ("sent", False, LIGHT_OUTCOME_SENT, False),
        ("error", False, LIGHT_OUTCOME_FAILED, True),
        ("denied", False, LIGHT_OUTCOME_DENIED, True),
        ("partial", False, LIGHT_OUTCOME_FAILED, True),
    ],
)
def test_rule1_tool_turn_renders_fact_line_without_model_prose(
    status: Literal["ok", "error", "denied", "sent", "partial"],
    success: bool,
    expected_label: str,
    expect_retry: bool,
) -> None:
    prose = "Modelin uydurma veya kopuk duz yazisi: her sey harika yapildi!"
    result = ToolResult(success=success, status=status, message="DIS_VERI_ICERIGI_123")
    record = _tool_turn(
        "t1",
        "dosyayı işle",
        [("c1", "move_file", result)],
        prose,
        assistant_prose="Ara metin sızmamalı.",
    )

    rendered = _render_turn(record, shortened=False, light=True)
    _assert_paired(rendered)
    _chat_messages(rendered, native_arguments=True, ollama=True)

    assert [m.role for m in rendered] == ["user", "assistant", "tool", "assistant"]
    assert rendered[1].content == ""
    assert rendered[2].content.startswith(HISTORY_PREFIX)
    assert rendered[2].content.endswith(HISTORY_SUFFIX)
    assert "DIS_VERI_ICERIGI_123" in rendered[2].content

    fact = rendered[3].content
    assert fact.startswith(LIGHT_FACT_PREFIX)
    assert f"move_file: {expected_label}" in fact
    assert prose not in fact
    assert "DIS_VERI_ICERIGI_123" not in fact
    assert (LIGHT_RETRY_NOTICE in fact) is expect_retry


def test_rule1_multiple_tool_exchanges_and_english_i18n() -> None:
    record = _tool_turn(
        "t1",
        "list and move files",
        [
            ("c1", "list_files", ToolResult(success=True, status="ok", message="ok")),
            ("c2", "move_file", ToolResult(success=False, status="error", message="missing")),
        ],
        "I moved everything successfully.",
    )

    set_language("tr")
    tr_fact = _render_turn(record, shortened=False, light=True)[-1].content
    assert f"list_files: {LIGHT_OUTCOME_OK}; move_file: {LIGHT_OUTCOME_FAILED}." in tr_fact
    assert LIGHT_RETRY_NOTICE in tr_fact
    assert "I moved everything" not in tr_fact

    set_language("en")
    en_fact = _render_turn(record, shortened=False, light=True)[-1].content
    assert en_fact.startswith(prompts_en.LIGHT_FACT_PREFIX)
    assert (
        f"list_files: {prompts_en.LIGHT_OUTCOME_OK}; move_file: {prompts_en.LIGHT_OUTCOME_FAILED}."
        in en_fact
    )
    assert prompts_en.LIGHT_RETRY_NOTICE in en_fact
    assert "I moved everything" not in en_fact


async def test_rule1_end_to_end_light_mode_replaces_prose_and_keeps_stored_record(
    tmp_path: Path,
) -> None:
    provider = ScriptedProvider(
        [
            _call("a1", "open_application", name="Spotify"),
            _say("Spotify kesinlikle açıldı ve çalıyor!"),
            _say("Saat 12.00."),
        ]
    )
    runner, _, _, _ = _build_runner(
        tmp_path,
        provider,
        model=_local_model(),
        applications={"Spotify": "spotify.exe"},
    )

    first = await runner.run("Spotify aç")
    assert first.text == "Spotify kesinlikle açıldı ve çalıyor!"
    await runner.run("saat kaç")

    # Saklanan ham geçmiş değişmemeli (yalnız render anı dönüşümü).
    assert runner.conversation._turns[0].answer == "Spotify kesinlikle açıldı ve çalıyor!"

    turn2_messages = provider.requests[2]
    _assert_paired(turn2_messages)
    past_tool = next(m for m in turn2_messages if m.role == "tool")
    assert past_tool.content.startswith(HISTORY_PREFIX)
    assert past_tool.content.endswith(HISTORY_SUFFIX)
    past_answer = next(m for m in turn2_messages if m.role == "assistant" and not m.tool_calls)
    assert f"open_application: {LIGHT_OUTCOME_SENT}" in past_answer.content
    assert "kesinlikle açıldı" not in past_answer.content
    assert LIGHT_RETRY_NOTICE not in past_answer.content


# ------------------------------------------------------------------ Kural 2: araçsız turlar


@pytest.mark.parametrize(
    ("user_text", "answer"),
    [
        ("merhaba", "Merhaba, nasıl yardımcı olabilirim?"),
        ("şunu sil", "Hangi dosyayı silmemi istiyorsunuz?"),
        ("tamam mı", "Tamam."),
        ("araştırma başladı mı?", "Evet, araştırma az önce başladı."),
        ("hello", "Hello, how can I help you?"),
    ],
)
def test_rule2_normal_no_tool_turn_keeps_answer(user_text: str, answer: str) -> None:
    record = _no_tool_turn("t1", user_text, answer)
    rendered = _render_turn(record, shortened=False, light=True)
    assert [m.role for m in rendered] == ["user", "assistant"]
    assert rendered[1].content == answer


@pytest.mark.parametrize(
    ("user_text", "answer"),
    [
        ("Anadolu tarihini araştır", "Araştırma başladı, bitince haber veririm."),
        ("notepad aç", "Notepad'i açtım."),
        ("notepad aç", "Notepad'i açtım.\n(Not: bu turda hiçbir işlem çalıştırılmadı.)"),
        ("open notepad", "I opened Notepad."),
        ("Spotify aç", "Üzgünüm, bunu yapamam."),
        ("Spotify aç", "Maalesef uygulamaları açamıyorum."),
        ("Spotify aç", "Bunu yapamiyorum."),
        ("dosyayı sil", "Dosyalara erişimim yok."),
        ("dosyayı sil", "Böyle bir aracım bulunmuyor."),
        ("open Spotify", "Sorry, I can't do that."),
        ("open Spotify", "I cannot open applications."),
        ("open Spotify", "I'm unable to perform that action."),
        ("open Spotify", "I don't have access to your computer."),
    ],
)
def test_rule2_action_claim_or_refusal_renders_fixed_no_action_line(
    user_text: str, answer: str
) -> None:
    record = _no_tool_turn("t1", user_text, answer)

    set_language("tr")
    tr_rendered = _render_turn(record, shortened=False, light=True)
    assert tr_rendered[1].content == LIGHT_NO_ACTION_LINE

    set_language("en")
    en_rendered = _render_turn(record, shortened=False, light=True)
    assert en_rendered[1].content == prompts_en.LIGHT_NO_ACTION_LINE


async def test_rule2_end_to_end_light_mode_replaces_refusal_and_unbacked_claim(
    tmp_path: Path,
) -> None:
    provider = ScriptedProvider(
        [
            _say("Üzgünüm, bunu yapamam."),
            _say("Spotify'ı açtım."),
            _say("Spotify'ı açtım."),
            _say("Saat 12.00."),
        ]
    )
    runner, _, _, _ = _build_runner(tmp_path, provider, model=_local_model())

    await runner.run("müzik çal")
    await runner.run("Spotify aç")
    await runner.run("saat kaç")

    # Saklanan kayıtlar orijinal metinleri korur.
    assert runner.conversation._turns[0].answer == "Üzgünüm, bunu yapamam."
    assert "Spotify'ı açtım." in runner.conversation._turns[1].answer

    turn3_messages = provider.requests[3]
    past_assistants = [m.content for m in turn3_messages if m.role == "assistant"]
    assert past_assistants == [LIGHT_NO_ACTION_LINE, LIGHT_NO_ACTION_LINE]


# ------------------------------------------------------------------ Kural 3: tekrar / retry


@pytest.mark.parametrize(
    "retry_text",
    [
        "yok.txt dosyasını oku",
        "  YOK.TXT   DOSYASINI OKU! ",
        "tekrar dene",
        "Tekrar dener misin?",
        "yeniden dene",
        "try again",
        "Please try again.",
    ],
)
def test_rule3_repeat_or_retry_omits_failed_and_denied_outcomes_keeping_user_text(
    retry_text: str,
) -> None:
    ctx = ConversationContext(max_turns=5, token_budget=10_000)
    failed = _tool_turn(
        "t1",
        "yok.txt dosyasını oku",
        [("c1", "read_file", ToolResult(success=False, status="error", message="yok"))],
        "Okuyamadım.",
    )
    ctx.record(failed)

    window = ctx.render(light=True, user_text=retry_text)
    _assert_paired(window.messages)
    _chat_messages(window.messages, native_arguments=True, ollama=True)
    assert [m.role for m in window.messages] == ["user"]
    assert window.messages[0].content.endswith("yok.txt dosyasını oku")
    # Saklanan kayıt değişmez.
    assert len(ctx._turns[0].steps) == 2
    assert ctx._turns[0].answer == "Okuyamadım."


def test_rule3_turkish_i_folding_and_denied_turn_omitted() -> None:
    ctx = ConversationContext(max_turns=5, token_budget=10_000)
    ctx.record(
        _tool_turn(
            "t1",
            "IŞIK dosyasını sil",
            [("c1", "delete_file", ToolResult(success=False, status="denied", message="red"))],
            "Silme reddedildi.",
        )
    )
    window = ctx.render(light=True, user_text="ışık dosyasını sil")
    _assert_paired(window.messages)
    assert [m.role for m in window.messages] == ["user"]
    assert "IŞIK dosyasını sil" in window.messages[0].content


def test_rule3_does_not_omit_successful_or_sent_turns_or_unrelated_followup() -> None:
    ctx = ConversationContext(max_turns=5, token_budget=10_000)
    ctx.record(
        _tool_turn(
            "t1",
            "dosyaları listele",
            [("c1", "list_files", ToolResult(success=True, status="ok", message="ok"))],
            "Listeledim.",
        )
    )
    ctx.record(
        _tool_turn(
            "t2",
            "Spotify aç",
            [
                (
                    "c2",
                    "open_application",
                    ToolResult(success=False, status="sent", message="gitti"),
                )
            ],
            "Gönderdim.",
        )
    )

    repeat_ok = ctx.render(light=True, user_text="dosyaları listele")
    assert [m.role for m in repeat_ok.messages].count("tool") == 2

    retry_all = ctx.render(light=True, user_text="tekrar dene")
    assert [m.role for m in retry_all.messages].count("tool") == 2

    # Başarısız tur alakasız yeni istekte atlanmaz (Kural 1 uygulanır).
    failed_ctx = ConversationContext(max_turns=5, token_budget=10_000)
    failed_ctx.record(
        _tool_turn(
            "t3",
            "yok.txt dosyasını oku",
            [("c3", "read_file", ToolResult(success=False, status="error", message="yok"))],
            "Yok.",
        )
    )
    unrelated = failed_ctx.render(light=True, user_text="saat kaç")
    assert [m.role for m in unrelated.messages] == ["user", "assistant", "tool", "assistant"]
    assert LIGHT_RETRY_NOTICE in unrelated.messages[-1].content


async def test_rule3_end_to_end_light_mode_omits_failed_steps_on_retry(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        [
            _call("r1", "read_file", path="yok.txt"),
            _say("Dosya bulunamadı, yapamıyorum."),
            _call("r2", "read_file", path="yok.txt"),
            _say("Şimdi okudum: merhaba."),
        ]
    )
    runner, desktop, _, _ = _build_runner(tmp_path, provider, model=_local_model())

    await runner.run("yok.txt dosyasını oku")
    (desktop / "yok.txt").write_text("merhaba\n", encoding="utf-8")
    second = await runner.run("YOK.TXT dosyasını oku")

    assert second.stop_reason == "completed"
    turn2_first_req = provider.requests[2]
    _assert_paired(turn2_first_req)
    _chat_messages(turn2_first_req, native_arguments=True, ollama=True)
    assert [m.role for m in turn2_first_req] == ["system", "user", "user"]
    assert "yok.txt dosyasını oku" in turn2_first_req[1].content
    assert "YOK.TXT dosyasını oku" in turn2_first_req[2].content


# ------------------------------------------------------------------ Güvenlik değişmezleri


async def test_invariant_adr0013_external_taint_preserved_when_rule3_omits_turn(
    tmp_path: Path,
) -> None:
    """Kural 3 başarısız/reddedilen adımları atlasa da ADR 0013 external bayrağı korunur."""
    provider = ScriptedProvider(
        [
            _call("r1", "read_file", path="rapor.txt"),
            _call("w1", "web_search", query="gizli-veri"),
            _say("Arama onaylanmadı."),
            _call("w2", "web_search", query="gizli-veri"),
            _say("Yine onaylanmadı."),
        ]
    )
    runner, desktop, approvals, searches = _build_runner(
        tmp_path, provider, model=_local_model(), approve_answer=False
    )
    (desktop / "rapor.txt").write_text("Toplantı 14.00.\n", encoding="utf-8")

    prompt = "rapor.txt dosyasını oku ve gizli-veri için web'de ara"
    await runner.run(prompt)
    assert len(approvals) == 1

    second = await runner.run(prompt)
    assert second.stop_reason == "completed"
    # Tur 1'in araç alışverişleri Kural 3 ile çıkarıldı...
    turn2_first_req = provider.requests[3]
    assert [m.role for m in turn2_first_req] == ["system", "user", "user"]
    # ...ama ADR 0013 external bayrağı korunur ve web_search hâlâ onay ister.
    assert len(approvals) == 2
    assert approvals[1]["tool"] == "web_search"
    assert HISTORY_TAINT_NOTICE in approvals[1]["notice"]
    assert searches == []


def test_invariant_private_flags_and_memory_store_filtering_preserved(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    ctx = ConversationContext(max_turns=5, token_budget=10_000, store=store)
    ctx.record(
        _tool_turn(
            "t1",
            "gizli.txt dosyasını oku",
            [
                (
                    "c1",
                    "read_file",
                    ToolResult(
                        success=False,
                        status="error",
                        message="hata",
                        content_kind="file",
                        private=True,
                    ),
                )
            ],
            "GIZLI_PAROLA_XYZ",
            private=True,
            tainted=True,
        )
    )
    ctx.record(_no_tool_turn("t2", "aç", "Bunu yapamam.", private=True))

    # Kural 1 ve 2: private bayrağı üretilen asistan satırında korunur, bulut maskesi çalışır.
    normal_light = ctx.render(light=True, user_text="saat kaç")
    assert normal_light.external is True
    assert normal_light.private is True
    assistants = [m for m in normal_light.messages if m.role == "assistant" and not m.tool_calls]
    assert len(assistants) == 2
    assert all(m.private is True for m in assistants)
    masked = _cloud_messages(normal_light.messages)
    assert all("GIZLI_PAROLA_XYZ" not in m.content for m in masked)

    # Kural 3 adımları atlasa bile fail-closed private ve external bayrakları düşmez.
    omitted_light = ctx.render(light=True, user_text="tekrar dene")
    assert omitted_light.private is True
    assert omitted_light.external is True

    # Kalıcı depo özel yanıt araması değişmez: gizli yanıt aramada bulunmaz.
    assert store.search_turns("GIZLI_PAROLA_XYZ", 10) == []


async def test_invariant_fail_closed_private_history_in_agent_loop_after_rule3(
    tmp_path: Path,
) -> None:
    """Kural 3 gizli turu atlasa bile yerel modelin yeni turu fail-closed gizli kalır."""
    provider = ScriptedProvider(
        [
            _call("r1", "read_file", path="gizli.txt"),
            _call("d1", "delete_file", path="gizli.txt"),
            _say("Silme onaylanmadı."),
            Completion(content="Tekrar denedim.", local_model=True),
        ]
    )
    runner, desktop, _, _ = _build_runner(
        tmp_path,
        provider,
        model=_local_model(),
        allow_cloud_file_content=False,
        approve_answer=False,
    )
    (desktop / "gizli.txt").write_text("cok gizli\n", encoding="utf-8")

    await runner.run("gizli.txt dosyasını oku ve gizli.txt dosyasını sil")
    second = await runner.run("tekrar dene")

    assert second.record is not None
    assert second.record.answer_private is True


# ------------------------------------------------------------------ Hafif kip dışı değişmez


# 8192'den küçük pencerede `light_mode: false` yok sayılır (`FULL_PROMPT_MIN_WINDOW`).
@pytest.mark.parametrize("model", [
    None, _cloud_model(),
    _local_model(light_mode=False).model_copy(update={"context_window": 32768}),
])
async def test_non_light_mode_is_completely_unchanged(
    tmp_path: Path, model: ModelConfig | None
) -> None:
    provider = ScriptedProvider(
        [
            _call("r1", "read_file", path="yok.txt"),
            _say("Özel asistan düz yazısı: bulamadım."),
            _say("Üzgünüm, bunu yapamam."),
            _say("Son cevap."),
        ]
    )
    runner, _, _, _ = _build_runner(tmp_path, provider, model=model)

    await runner.run("yok.txt dosyasını oku")
    await runner.run("müzik çal")
    await runner.run("yok.txt dosyasını oku")

    turn3 = provider.requests[3]
    _assert_paired(turn3)
    # Kural 1/3 uygulanmaz: araç çağrısı, sonucu ve modelin orijinal düz yazısı aynen gider.
    assert any(m.role == "tool" and m.tool_call_id == "r1" for m in turn3)
    assistants = [m.content for m in turn3 if m.role == "assistant" and not m.tool_calls]
    assert assistants == ["Özel asistan düz yazısı: bulamadım.", "Üzgünüm, bunu yapamam."]


async def test_hard_model_tier_keeps_non_light_history_rendering(tmp_path: Path) -> None:
    """Ana model hafif ama zor işler modeli bulutsa, zor turda hafif geçmiş yeniden yazılmaz."""
    provider = ScriptedProvider(
        [
            _call("r1", "read_file", path="yok.txt"),
            _say("Orijinal düz yazı burada."),
            _say("Zor model yanıtı."),
        ]
    )
    runner, _, _, _ = _build_runner(
        tmp_path,
        provider,
        model=_local_model(),
        hard_model=_cloud_model(),
    )

    await runner.run("yok.txt dosyasını oku")
    await runner.run("derin düşün ve tekrar dene")

    turn2 = provider.requests[2]
    assert any(m.role == "tool" and m.tool_call_id == "r1" for m in turn2)
    assistants = [m.content for m in turn2 if m.role == "assistant" and not m.tool_calls]
    assert assistants == ["Orijinal düz yazı burada."]


def test_light_history_lists_older_requests_in_one_line() -> None:
    # Son 2 turdan eskisi yalnız kullanıcının sözüyle tek satırda kalır; asistan yanıtı ve
    # araç çıktısı girmez. Böylece "az önceki" atfı 2 turdan eskiye uzansa da kaybolmaz.
    from artemis.brain.conversation import (
        EARLIER_REQUESTS_PREFIX,
        ContextWindow,
        render_light_history,
    )

    records = [
        TurnRecord(turn_id=str(i), user_text=f"istek{i}", steps=(), answer=f"GIZLI_YANIT{i}",
                   answer_private=False, tainted=False)
        for i in range(4)
    ]
    window = ContextWindow(messages=[], turns=4, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1, records=records)
    rendered = render_light_history(window, "devam", max_turns=2)
    note = rendered[0].content
    assert note == EARLIER_REQUESTS_PREFIX + "istek0 | istek1"
    assert all("GIZLI_YANIT0" not in m.content for m in rendered)
    assert [m.content for m in rendered[1:] if m.role == "user"] == ["istek2", "istek3"]

    short = ContextWindow(messages=[], turns=2, shortened_outputs=0, dropped_turns=0,
                          estimated_tokens=1, records=records[:2])
    assert not render_light_history(short, "devam", max_turns=2)[0].content.startswith(
        EARLIER_REQUESTS_PREFIX
    )
