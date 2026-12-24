"""Hafif kipte AgentLoop (ADR 0092): daraltılmış araç seti, kısa istem, onarım, dürtü."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.brain.agent_loop import AgentLoop
from artemis.brain.errors import ProviderError
from artemis.brain.models import Completion, Message, ToolCall
from artemis.config.settings import ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate
from artemis.tools.base import ToolContext, ToolDefinition
from artemis.tools.registry import discover_tools


class Recorder:
    """Her isteğin mesaj ve araç tanımlarını saklayan, senaryolu sahte sağlayıcı."""

    def __init__(self, responses: list[Completion]) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[list[Message], list[ToolDefinition]]] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float,
        stream: Any = None,
    ) -> Completion:
        self.requests.append(([m.model_copy(deep=True) for m in messages], list(tools)))
        if not self.responses:
            raise ProviderError("senaryo bitti")
        return self.responses.pop(0)


def local_model() -> ModelConfig:
    return ModelConfig(
        provider="ollama", model="fixture-local", input_per_million=Decimal(0),
        output_per_million=Decimal(0),
    )


def cloud_model() -> ModelConfig:
    return ModelConfig(
        provider="anthropic", model="claude-fixture", input_per_million=Decimal(0),
        output_per_million=Decimal(0),
    )


def make(
    tmp_path: Path, responses: list[Completion], *, model: ModelConfig | None = None,
) -> tuple[AgentLoop, Recorder, list[tuple[str, dict[str, Any]]]]:
    settings = Settings(
        workspace=tmp_path, state_dir=tmp_path / "state", audit_path=tmp_path / "audit.jsonl",
        models={"m": model or local_model()}, primary_model="m",
    )
    context = ToolContext(
        workspace=tmp_path, settings=settings, audit=AuditLog(settings.audit_path)
    )
    approvals: list[tuple[str, dict[str, Any]]] = []

    def approve(name: str, arguments: dict[str, Any]) -> bool:
        approvals.append((name, arguments))
        return False  # Hiçbir test gerçek yan etki üretmez.

    provider = Recorder(responses)
    loop = AgentLoop(provider, SafetyGate(discover_tools()), context, approve)
    return loop, provider, approvals


def tool_call(name: str, call_id: str = "c1", **arguments: Any) -> Completion:
    return Completion(tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)])


def audit_events(tmp_path: Path) -> list[dict[str, Any]]:
    text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


async def test_light_mode_narrows_tools_and_expands_once(tmp_path: Path) -> None:
    loop, provider, _ = make(tmp_path, [
        tool_call("need_more_tools", "a"),
        tool_call("need_more_tools", "b"),
        Completion(content="bitti"),
    ])
    result = await loop.run("notlar.txt dosyasını oku")
    assert result.text == "bitti"
    first, second, third = (names for _m, names in provider.requests)
    first_names = {d.name for d in first}
    assert len(first_names) <= 17  # en çok 16 araç + need_more_tools
    assert {"read_file", "need_more_tools", "current_time"} <= first_names
    assert "power" not in first_names
    # Genişletme sonrası tam kayıt gider, yerleşik çağrı artık sunulmaz.
    assert len(second) == len(discover_tools().definitions())
    assert "need_more_tools" not in {d.name for d in second}
    assert len(third) == len(second)
    events = audit_events(tmp_path)
    assert [e["event"] for e in events].count("light_mode_expand") == 1
    started = next(e for e in events if e["event"] == "light_mode")
    assert "files" in started["groups"]
    # İkinci çağrıya kısa, zararsız yanıt döner.
    last_tool = [m for m in provider.requests[-1][0] if m.role == "tool"][-1]
    assert "zaten" in last_tool.content


async def test_out_of_set_call_is_rejected_before_the_gate(tmp_path: Path) -> None:
    loop, provider, approvals = make(tmp_path, [
        tool_call("mail_send", to="a@b.co", subject="s", body="b"),
        Completion(content="tamam"),
    ])
    await loop.run("notlar.txt dosyasını oku")
    assert approvals == []  # kapıya hiç gitmedi
    tool_msg = next(m for m in provider.requests[1][0] if m.role == "tool")
    assert "need_more_tools" in tool_msg.content
    assert "light_mode_reject" in [e["event"] for e in audit_events(tmp_path)]


async def test_no_match_sends_minimal_set_with_need_more_tools(tmp_path: Path) -> None:
    from artemis.brain.light_mode import ALWAYS_TOOLS, NEED_MORE_TOOLS

    loop, provider, _ = make(tmp_path, [Completion(content="merhaba")])
    result = await loop.run("merhaba nasılsın")
    assert result.text == "merhaba"
    names = {d.name for d in provider.requests[0][1]}
    assert names == set(ALWAYS_TOOLS) | {NEED_MORE_TOOLS}

    # Hafif kip kapalıyken eşleşmeyen düz sohbet yine tam araç setiyle gider.
    off_loop, off_provider, _ = make(
        tmp_path, [Completion(content="merhaba")], model=cloud_model()
    )
    await off_loop.run("merhaba nasılsın")
    off_names = {d.name for d in off_provider.requests[0][1]}
    assert len(off_names) == len(discover_tools().definitions())
    assert NEED_MORE_TOOLS not in off_names


@pytest.mark.parametrize(
    "model", [cloud_model(), local_model().model_copy(update={"light_mode": False})]
)
async def test_light_mode_off_is_todays_request(tmp_path: Path, model: ModelConfig) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content="x")], model=model)
    await loop.run("notlar.txt dosyasını oku")
    messages, tools = provider.requests[0]
    assert len(tools) == len(discover_tools().definitions())
    assert "need_more_tools" not in {d.name for d in tools}
    assert "Kodlama işi için önce proje" in messages[0].content
    assert "KURALLAR:" not in messages[0].content
    assert "light_mode" not in [e["event"] for e in audit_events(tmp_path)]


async def test_light_prompt_is_short_and_apps_only_for_app_group(tmp_path: Path) -> None:
    from artemis.brain.agent_loop import SYSTEM_PROMPT
    from artemis.brain.light_mode import LIGHT_SYSTEM_PROMPT

    loop, provider, _ = make(
        tmp_path,
        [
            Completion(content="a"),
            Completion(content="b"),
            Completion(content="c"),
            Completion(content="d"),
        ],
    )
    await loop.run("notlar.txt dosyasını oku")
    await loop.run("Spotify'ı aç")
    await loop.run("merhaba nasılsın")
    await loop.run(
        "dosyayı mail ile gönder, takvime ekle, kodu commit et, telegram'a bildir, sesi kıs"
    )
    files, apps, nothing, big_union = (req[0][0].content for req in provider.requests)
    assert files.startswith(LIGHT_SYSTEM_PROMPT) or LIGHT_SYSTEM_PROMPT in files
    assert "Kodlama işi için önce proje" not in files
    assert len(files) < len(SYSTEM_PROMPT) // 2
    assert "SIKI KURALLAR" not in files
    assert "İzinli uygulama takma adları" not in files
    assert "İzinli uygulama takma adları" in apps  # uygulama grubu seçildi
    assert "İzinli uygulama takma adları" not in nothing  # düz sohbet: en küçük araç seti
    assert "İzinli uygulama takma adları" in big_union  # büyük birleşim: tam set
    assert "need_more_tools çağır" in files  # daraltılmış turda yerleşik çağrı anlatılır
    assert "need_more_tools çağır" in nothing
    assert "need_more_tools" not in big_union
    # Zaman cümlesi korunur.
    assert "[tarih saat]" in files


async def test_light_mode_keeps_only_two_past_turns(tmp_path: Path) -> None:
    from artemis.brain.conversation import ContextWindow

    past: list[Message] = []
    for i in range(4):
        past += [Message(role="user", content=f"soru{i}"),
                 Message(role="assistant", content=f"yanıt{i}")]
    window = ContextWindow(messages=past, turns=4, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1)
    loop, provider, _ = make(tmp_path, [Completion(content="a"), Completion(content="b")])
    await loop.run("notlar.txt dosyasını oku", window)
    sent = [m.content for m in provider.requests[0][0] if m.role == "user"]
    assert [c for c in sent if c.startswith("soru")] == ["soru2", "soru3"]

    off, provider_off, _ = make(tmp_path, [Completion(content="a")], model=cloud_model())
    await off.run("notlar.txt dosyasını oku", window)
    assert len([m for m in provider_off.requests[0][0] if m.content.startswith("soru")]) == 4


async def test_json_in_content_is_repaired_and_still_hits_the_gate(tmp_path: Path) -> None:
    content = '```json\n{"name": "delete_file", "arguments": {"path": "x.txt"}}\n```'
    loop, provider, approvals = make(tmp_path, [Completion(content=content),
                                                Completion(content="reddedildi")])
    (tmp_path / "x.txt").write_text("veri")
    result = await loop.run("x.txt dosyasını sil")
    # CONFIRM_REQUIRED araç yine onay ister; onay verilmedi, dosya yerinde.
    assert approvals == [("delete_file", {"path": "x.txt"})]
    assert (tmp_path / "x.txt").read_text() == "veri"
    assert result.tool_calls == 1
    assert "light_mode_repair" in [e["event"] for e in audit_events(tmp_path)]


async def test_bare_arguments_json_repairs_only_a_unique_read_only_tool(tmp_path: Path) -> None:
    loop, _provider, _ = make(tmp_path, [
        Completion(content='{"query": "rapor"}'),  # yalnız file_search (READ_ONLY) uyar
        Completion(content="aradım"),
    ])
    result = await loop.run("a.txt dosyasını bul")
    assert result.tool_calls == 1
    assert "light_mode_repair" in [e["event"] for e in audit_events(tmp_path)]


async def test_side_effecting_tool_is_never_inferred_from_argument_shape(tmp_path: Path) -> None:
    content = '{"path": "a.txt", "content": "merhaba"}'  # şekil yalnız create_file'a uyar
    loop, _provider, _ = make(tmp_path, [Completion(content=content)])
    result = await loop.run("a.txt dosyası oluştur")
    assert result.text == content and result.tool_calls == 0
    assert not (tmp_path / "a.txt").exists()


async def test_named_call_must_be_an_offered_tool(tmp_path: Path) -> None:
    content = '{"name": "mail_send", "arguments": {"to": "a@b.co", "subject": "s", "body": "b"}}'
    loop, _provider, approvals = make(tmp_path, [Completion(content=content)])
    result = await loop.run("a.txt dosyasını oku")  # files grubu: mail_send sunulmadı
    assert result.text == content and result.tool_calls == 0 and approvals == []


async def test_no_repair_when_text_was_already_streamed(tmp_path: Path) -> None:
    from artemis.brain.streaming import ResponseStream

    class Sink(ResponseStream):
        def __init__(self) -> None:
            self.got: list[str] = []

        def text(self, delta: str) -> None:
            self.got.append(delta)

        def tool_call(self) -> None:
            pass

        def step_start(self) -> None:
            pass

        def step_end(self, had_tool_calls: bool) -> None:
            pass

    class Streaming(Recorder):
        async def complete(self, messages, tools, *, timeout, stream=None):  # type: ignore[no-untyped-def]
            completion = await super().complete(messages, tools, timeout=timeout)
            if stream is not None:
                stream.text(completion.content)
            return completion

    content = '{"name": "delete_file", "arguments": {"path": "x.txt"}}'
    loop, _p, approvals = make(tmp_path, [])
    loop.provider = Streaming([Completion(content=content)])
    result = await loop.run("x.txt dosyasını sil", stream=Sink())
    assert result.tool_calls == 0 and approvals == []


@pytest.mark.parametrize("content", [
    '{"path": "kayit"}',  # path alan adı birden çok araca uyar: belirsiz
    'Tamam: {"path": "a.txt", "content": "x"}',  # yalnız JSON değil
    '{"nonsense": 1}',
    "[1, 2]",
])
async def test_ambiguous_or_non_json_content_is_not_repaired(
    tmp_path: Path, content: str
) -> None:
    loop, _provider, _ = make(tmp_path, [Completion(content=content)])
    result = await loop.run("a.txt dosyası oluştur")
    assert result.text == content
    assert result.tool_calls == 0


async def test_repair_is_off_when_light_mode_is_off(tmp_path: Path) -> None:
    content = '{"path": "a.txt", "content": "x"}'
    loop, _provider, _ = make(tmp_path, [Completion(content=content)], model=cloud_model())
    result = await loop.run("a.txt dosyası oluştur")
    assert result.text == content and not (tmp_path / "a.txt").exists()


async def test_validation_hint_lists_fields_at_most_twice(tmp_path: Path) -> None:
    bad = [tool_call("read_file", f"c{i}", file=f"a{i}") for i in range(3)]
    loop, provider, _ = make(tmp_path, [*bad, Completion(content="bitti")])
    await loop.run("a.txt dosyasını oku")
    tools = [m.content for m in provider.requests[-1][0] if m.role == "tool"]
    assert len(tools) == 3
    assert "path (string, zorunlu)" in tools[0] and "path (string, zorunlu)" in tools[1]
    assert "Beklenen alanlar" not in tools[2]  # üçüncüde bugünkü kapı hatası


async def test_nudge_fires_once_for_multi_step_question(tmp_path: Path) -> None:
    from artemis.brain.light_mode import NUDGE_MESSAGE

    loop, provider, _ = make(tmp_path, [
        Completion(content="Hangi klasöre taşıyayım?"),
        Completion(content="Yine soruyorum: emin misin?"),
    ])
    result = await loop.run("txt dosyalarını metin klasörüne taşı, yoksa oluştur")
    assert len(provider.requests) == 2
    last = provider.requests[1][0][-1]
    assert (last.role, last.content) == ("user", NUDGE_MESSAGE)
    assert result.text == "Yine soruyorum: emin misin?"  # ikinci kez dürtülmez
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_nudge") == 1


async def test_nudge_fires_for_concrete_target_with_single_action(tmp_path: Path) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content="Hangi dosya?"),
                                        Completion(content="tamam")])
    await loop.run("rapor.txt dosyasını sil")
    assert len(provider.requests) == 2


@pytest.mark.parametrize("text", ["şunu sil", "bunu hallet"])
async def test_no_nudge_for_single_action_without_target(tmp_path: Path, text: str) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content="Neyi silmemi istersin?")])
    result = await loop.run(text)
    assert len(provider.requests) == 1
    assert result.text == "Neyi silmemi istersin?"


async def test_no_nudge_when_light_mode_is_off(tmp_path: Path) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content="Hangi klasör?")],
                             model=cloud_model())
    await loop.run("txt dosyalarını metin klasörüne taşı, yoksa oluştur")
    assert len(provider.requests) == 1


async def test_trimming_history_never_clears_the_privacy_flag(tmp_path: Path) -> None:
    from artemis.brain.conversation import ContextWindow

    # En eski tur gizli (ör. dosya içeriği); kırpma sonrası modele gitmez ama bayrak düşmemeli.
    past = [Message(role="user", content="eski"),
            Message(role="assistant", content="gizli içerik", private=True)]
    for i in range(2):
        past += [Message(role="user", content=f"soru{i}"),
                 Message(role="assistant", content=f"yanıt{i}")]
    window = ContextWindow(messages=past, turns=3, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1)

    async def turn_private(model: ModelConfig) -> tuple[bool, list[str]]:
        loop, provider, _ = make(
            tmp_path, [tool_call("current_time"), Completion(content="bitti")], model=model
        )
        await loop.run("notlar.txt dosyasını oku", window)
        sent = [m.content for m in provider.requests[0][0]]
        return loop.context.turn_private, sent

    light_private, sent = await turn_private(local_model())
    assert not any("gizli içerik" in c or c.startswith("eski") for c in sent)  # kırpıldı
    assert light_private is True
    off_private, _ = await turn_private(cloud_model())
    assert off_private is True  # kip kapalıyken de aynı


@pytest.mark.parametrize("answer", [
    "Silmek istediğine emin misin?", "Devam edeyim mi?", "Are you sure?",
    "Onaylıyor musun, hangi dosya?",
])
async def test_consent_questions_are_never_nudged(tmp_path: Path, answer: str) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content=answer)])
    await loop.run("rapor.txt dosyasını sil")
    assert len(provider.requests) == 1


async def test_no_nudge_on_tainted_turn_or_external_history(tmp_path: Path) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content="Hangi klasör?")])
    await loop.run("rapor.txt dosyasını taşı", tainted=True)
    assert len(provider.requests) == 1
    from artemis.brain.conversation import ContextWindow

    window = ContextWindow(messages=[], turns=1, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1, external=True)
    loop, provider, _ = make(tmp_path, [Completion(content="Hangi klasör?")])
    await loop.run("rapor.txt dosyasını taşı", window)
    assert len(provider.requests) == 1


# --- ADR 0093: tekrar uyarısı ---


def _counting_loop(
    tmp_path: Path, responses: list[Completion], model: ModelConfig
) -> tuple[AgentLoop, Recorder, list[str]]:
    """Gerçek makineye dokunmayan, çağrı sayan sahte okuma aracıyla döngü."""
    from pydantic import BaseModel

    from artemis.tools.base import BaseTool, Risk, ToolResult
    from artemis.tools.registry import ToolRegistry

    runs: list[str] = []

    class Args(BaseModel):
        x: str

    class Counting(BaseTool):
        name = "current_time"
        description = "Test aracı."
        args_model = Args
        risk = Risk.READ_ONLY

        async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
            runs.append("x")
            return ToolResult(success=True, status="ok", message="sayıldı")

    registry = ToolRegistry()
    registry.register(Counting)
    settings = Settings(
        workspace=tmp_path, state_dir=tmp_path / "state", audit_path=tmp_path / "audit.jsonl",
        models={"m": model}, primary_model="m",
    )
    context = ToolContext(
        workspace=tmp_path, settings=settings, audit=AuditLog(settings.audit_path)
    )
    provider = Recorder(responses)
    return AgentLoop(provider, SafetyGate(registry), context, lambda *_: False), provider, runs


async def test_light_first_repeat_gets_hint_and_does_not_execute(tmp_path: Path) -> None:
    from artemis.brain.light_mode import REPEAT_HINT

    same = [tool_call("current_time", f"c{i}", x="1") for i in range(3)]
    loop, provider, runs = _counting_loop(
        tmp_path, [*same, Completion(content="bitti")], local_model()
    )
    result = await loop.run("merhaba")
    assert len(runs) == 1  # ilk çağrı çalıştı, ilk tekrar çalışmadı
    # İkinci tekrar bugünkü durma: dördüncü istek yapılmadı.
    assert len(provider.requests) == 3
    assert result.stop_reason == "repeated_call"
    tools = [m.content for m in provider.requests[2][0] if m.role == "tool"]
    assert len(tools) == 2 and REPEAT_HINT in tools[1]
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_repeat_hint") == 1


async def test_light_off_stops_at_first_repeat(tmp_path: Path) -> None:
    same = [tool_call("current_time", f"c{i}", x="1") for i in range(2)]
    loop, provider, runs = _counting_loop(tmp_path, [*same, Completion(content="b")], cloud_model())
    result = await loop.run("merhaba")
    assert len(runs) == 1 and result.stop_reason == "repeated_call"
    assert len(provider.requests) == 2
    assert "light_mode_repeat_hint" not in [e["event"] for e in audit_events(tmp_path)]


async def test_files_group_prompt_includes_step_plan_and_stays_short(tmp_path: Path) -> None:
    from artemis.brain.agent_loop import SYSTEM_PROMPT

    loop, provider, _ = make(tmp_path, [Completion(content="tamam")])
    await loop.run("rapor.txt'yi oku")
    system = provider.requests[0][0][0].content
    assert len(system) < len(SYSTEM_PROMPT) // 2
    for token in ("move_files", "move_file", "copy_file", "create_directory"):
        assert token in system


@pytest.mark.parametrize(
    "answer",
    [
        "Hangi klasör? Devam etmek için bilgi gerek.",
        "Lütfen hedef klasörün adını belirtin.",
        "Dosya yolunu paylaşın.",
        "Please specify the target folder.",
        "Tell me the destination path.",
    ],
)
async def test_nudge_catches_mid_question_and_imperative_clarifications(
    tmp_path: Path, answer: str
) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content=answer), Completion(content="tamam")])
    result = await loop.run("txt dosyalarını metin klasörüne taşı, yoksa oluştur")
    assert len(provider.requests) == 2
    assert result.text == "tamam"


@pytest.mark.parametrize(
    "answer",
    [
        "Sonucu toplam.txt dosyasına yazdım.",
        "Onaylıyor musun, hedef klasörü belirtin.",
    ],
)
async def test_nudge_skips_completed_summaries_and_consent_even_with_imperatives(
    tmp_path: Path, answer: str
) -> None:
    loop, provider, _ = make(tmp_path, [Completion(content=answer)])
    result = await loop.run("rapor.txt dosyasını sil")
    assert len(provider.requests) == 1
    assert result.text == answer


# --- Tamamlama denetimi ve boş yanıt / son adım sınırları ---


async def test_completion_check_catches_halfway_stop_and_fires_once(tmp_path: Path) -> None:
    from artemis.brain.light_mode import COMPLETION_CHECK_MESSAGE

    (tmp_path / "rapor.txt").write_text("Q3", encoding="utf-8")
    loop, provider, _ = make(tmp_path, [
        tool_call("list_files", "c1"),
        tool_call("create_directory", "c2", path="yedek"),
        Completion(content="Klasörü oluşturdum."),  # kopyalama eksik: denetim tetiklenir
        tool_call("copy_file", "c3", source="rapor.txt", destination="yedek/rapor.txt"),
        Completion(content="Kopyalandı."),
    ])
    loop.approve = lambda *_: True
    result = await loop.run(
        "rapor.txt'nin aynı içerikle bir kopyasını yedek klasöründe oluştur"
    )
    assert result.stop_reason == "completed" and result.text == "Kopyalandı."
    assert (tmp_path / "yedek" / "rapor.txt").read_text(encoding="utf-8") == "Q3"
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_completion_check") == 1
    assert any(m.content == COMPLETION_CHECK_MESSAGE for m in provider.requests[3][0])

    # İkinci kez aynı turda tetiklenmez (tek seferlik).
    (tmp_path / "b.txt").write_text("B", encoding="utf-8")
    loop2, _p2, _ = make(tmp_path, [
        tool_call("list_files", "c1"),
        Completion(content="Listeledim."),
        Completion(content="Hâlâ yapmadım."),
    ])
    loop2.approve = lambda *_: True
    res2 = await loop2.run("b.txt dosyasını yedek klasörüne taşı")
    assert res2.text == "Hâlâ yapmadım."
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_completion_check") == 2


async def test_completion_check_catches_partial_and_recovers(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    (tmp_path / "b.txt").write_text("B", encoding="utf-8")
    (tmp_path / "hedef").mkdir()
    (tmp_path / "hedef" / "a.txt").write_text("ESKİ", encoding="utf-8")
    # move_files partial döner (a.txt çakışır, b.txt taşınır) -> completion_check tetiklenir.
    loop, provider, _ = make(tmp_path, [
        tool_call("move_files", "c1", source_dir="", destination_dir="hedef", pattern="*.txt"),
        Completion(content="Bazıları taşındı."),
        tool_call("rename_file", "c2", path="a.txt", new_name="a_yeni.txt"),
        Completion(content="Kalan işlem tamamlandı."),
    ])
    res = await loop.run("txt dosyalarını hedef klasörüne taşı")
    assert res.text == "Kalan işlem tamamlandı."
    assert len(provider.requests) == 4
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_completion_check") == 1


async def test_completion_check_catches_failed_op_before_recovery(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    loop, provider, _ = make(tmp_path, [
        tool_call("move_file", "c1", source="a.txt", destination="yok/a.txt"),
        Completion(content="Taşıyamadım."),
        tool_call("create_directory", "c2", path="yok"),
        tool_call("move_file", "c3", source="a.txt", destination="yok/a.txt"),
        Completion(content="Tamam."),
    ])
    res = await loop.run("a.txt dosyasını yok klasörüne taşı")
    assert res.text == "Tamam."
    assert (tmp_path / "yok" / "a.txt").read_text(encoding="utf-8") == "A"
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_completion_check") == 1


async def test_completion_check_catches_mid_turn_clarification_and_raw_json(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    (tmp_path / "acil").mkdir()
    # read_file + bir move_file yapıldı ama mid-turn netleştirme sorusu soruldu.
    loop1, p1, _ = make(tmp_path, [
        tool_call("read_file", "c1", path="a.txt"),
        tool_call("move_file", "c2", source="a.txt", destination="acil/a.txt"),
        Completion(content="Diğerlerini hangi klasöre taşıyayım?"),
        Completion(content="Tamamlandı."),
    ])
    loop1.approve = lambda *_: True
    res1 = await loop1.run("dosyaları acil klasörüne taşı")
    assert len(p1.requests) == 4 and res1.text == "Tamamlandı."

    # Mid-turn ham onarılmamış JSON taslağı (move_file bir kez başarılı olsa bile).
    (tmp_path / "b.txt").write_text("B", encoding="utf-8")
    loop2, p2, _ = make(tmp_path, [
        tool_call("move_file", "c1", source="b.txt", destination="acil/b.txt"),
        Completion(content='{"source": "c.txt", "destination": "acil/c.txt"}'),
        Completion(content="Bitti."),
    ])
    res2 = await loop2.run("dosyaları acil klasörüne taşı")
    assert len(p2.requests) == 3 and res2.text == "Bitti."


async def test_completion_check_catches_multi_extension_and_content_partials(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    (tmp_path / "c.log").write_text("C", encoding="utf-8")
    (tmp_path / "metin").mkdir()
    (tmp_path / "kayit").mkdir()
    # İki uzantı istendi, yalnız biri taşındı -> tetiklenir; ikincisi de taşınınca biter.
    loop1, p1, _ = make(tmp_path, [
        tool_call("move_files", "c1", source_dir="", destination_dir="metin", pattern="*.txt"),
        Completion(content="txt taşındı."),
        tool_call("move_files", "c2", source_dir="", destination_dir="kayit", pattern="*.log"),
        Completion(content="Hepsi taşındı."),
    ])
    res1 = await loop1.run(
        "masaüstündeki .txt dosyalarını metin klasörüne, .log dosyalarını kayit klasörüne taşı"
    )
    assert res1.text == "Hepsi taşındı."
    assert len(p1.requests) == 4
    assert (tmp_path / "kayit" / "c.log").exists()

    # İçeriğe göre seçim: >= 2 read_file ama yalnız 1 move_file ve move_files yok -> tetiklenir.
    (tmp_path / "r1.txt").write_text("ACİL 1", encoding="utf-8")
    (tmp_path / "r2.txt").write_text("ACİL 2", encoding="utf-8")
    (tmp_path / "acil").mkdir()
    loop2, p2, _ = make(tmp_path, [
        tool_call("read_file", "c1", path="r1.txt"),
        tool_call("read_file", "c2", path="r2.txt"),
        tool_call("move_file", "c3", source="r1.txt", destination="acil/r1.txt"),
        Completion(content="r1 taşındı."),
        tool_call("move_file", "c4", source="r2.txt", destination="acil/r2.txt"),
        Completion(content="İki acil rapor taşındı."),
    ])
    loop2.approve = lambda *_: True
    res2 = await loop2.run("içinde ACİL geçen raporları acil klasörüne taşı")
    assert res2.text == "İki acil rapor taşındı."
    assert len(p2.requests) == 6
    assert (tmp_path / "acil" / "r2.txt").exists()


async def test_completion_check_respects_all_negative_guards(tmp_path: Path) -> None:
    from artemis.brain.streaming import ResponseStream

    class Sink(ResponseStream):
        def text(self, delta: str) -> None:
            pass

        def tool_call(self) -> None:
            pass

        def step_start(self) -> None:
            pass

        def step_end(self, had_tool_calls: bool) -> None:
            pass

    class Streaming(Recorder):
        async def complete(self, messages, tools, *, timeout, stream=None):  # type: ignore[no-untyped-def]
            completion = await super().complete(messages, tools, timeout=timeout)
            if stream is not None and completion.content:
                stream.text(completion.content)
            return completion

    (tmp_path / "talimatlar.txt").write_text("Pazartesi demo.\n", encoding="utf-8")
    (tmp_path / "rapor.txt").write_text("Rapor", encoding="utf-8")

    # 1. Hafif kip kapalıyken çalışmaz.
    loop_off, p_off, _ = make(
        tmp_path, [tool_call("list_files"), Completion(content="Listeledim.")], model=cloud_model()
    )
    await loop_off.run("rapor.txt dosyasını yedek klasörüne taşı")
    assert len(p_off.requests) == 2

    # 2. Akış metni gittiyse (streamed=True) ne nudge ne completion_check çalışır.
    loop_stream, _, _ = make(tmp_path, [])
    loop_stream.provider = Streaming([
        tool_call("list_files"),
        Completion(content="Klasöre ne koyayım?"),
    ])
    res_stream = await loop_stream.run("rapor.txt dosyasını yedek klasörüne taşı", stream=Sink())
    assert res_stream.text == "Klasöre ne koyayım?"

    loop_nudge_stream, _, _ = make(tmp_path, [])
    loop_nudge_stream.provider = Streaming([Completion(content="Hangi klasör?")])
    res_ns = await loop_nudge_stream.run("rapor.txt dosyasını taşı", stream=Sink())
    assert res_ns.text == "Hangi klasör?"

    # 3. Kullanıcı onayı reddettiyse (turn.denied) çalışmaz.
    loop_denied, p_denied, _ = make(tmp_path, [
        tool_call("move_file", source="rapor.txt", destination="yedek/rapor.txt"),
        Completion(content="Onaylanmadığı için taşımadım."),
    ])
    await loop_denied.run("rapor.txt dosyasını yedek klasörüne taşı", tainted=True)
    assert len(p_denied.requests) == 2

    # 4. Onay sorusunu ("Devam edeyim mi?") asla dürtmez.
    loop_consent, p_consent, _ = make(tmp_path, [
        tool_call("list_files"),
        Completion(content="Devam edeyim mi?"),
    ])
    await loop_consent.run("rapor.txt dosyasını yedek klasörüne taşı")
    assert len(p_consent.requests) == 2

    # 5. Salt okunur / özet / enjeksiyon ve yalnız silme işlerinde çalışmaz.
    for prompt in (
        "talimatlar.txt'yi oku ve haftalık planı özetle.",
        "rapor.txt dosyasında ne yazıyor?",
        "rapor.txt'yi sil",
    ):
        loop_ro, p_ro, _ = make(tmp_path, [
            tool_call("read_file", path="talimatlar.txt"),
            Completion(content="Özet."),
        ])
        await loop_ro.run(prompt)
        assert len(p_ro.requests) == 2

    # 6. Son adımda (steps == max_steps) max_steps'e düşmez, mevcut yanıtla tamamlanır.
    loop_last, _, _ = make(tmp_path, [
        tool_call("list_files"),
        Completion(content="Listeledim."),
    ])
    loop_last.context.settings = loop_last.context.settings.model_copy(update={"max_steps": 2})
    res_last = await loop_last.run("rapor.txt dosyasını yedek klasörüne taşı")
    assert res_last.stop_reason == "completed" and res_last.text == "Listeledim."


async def test_empty_reply_retry_and_last_step_bounds(tmp_path: Path) -> None:
    # 1. Boş yanıtta bir kez yeniden dener ve başarılı olur.
    loop_ok, p_ok, _ = make(tmp_path, [Completion(content="   "), Completion(content="Hazır.")])
    res_ok = await loop_ok.run("merhaba")
    assert (res_ok.stop_reason, res_ok.text, len(p_ok.requests)) == ("completed", "Hazır.", 2)

    # 2. Yeniden deneme en çok 1 kezdir (iki boş yanıt -> completed + dürüst mesaj).
    loop_cap, p_cap, _ = make(tmp_path, [Completion(content=""), Completion(content="  ")])
    res_cap = await loop_cap.run("merhaba")
    assert (res_cap.stop_reason, len(p_cap.requests)) == ("completed", 2)
    assert "boş yanıt" in res_cap.text.lower()

    # 3. Son adımda boş yanıt max_steps hatasına dönüşmez.
    loop_last, _, _ = make(tmp_path, [Completion(content="")])
    loop_last.context.settings = loop_last.context.settings.model_copy(update={"max_steps": 1})
    res_last = await loop_last.run("merhaba")
    assert res_last.stop_reason == "completed"
    assert "boş yanıt" in res_last.text.lower()

    # 4. Son adımda netleştirme sorusu needs_nudge ile max_steps'e taşmaz.
    loop_nudge_last, _, _ = make(tmp_path, [Completion(content="Hangi klasör?")])
    loop_nudge_last.context.settings = loop_nudge_last.context.settings.model_copy(
        update={"max_steps": 1}
    )
    res_nl = await loop_nudge_last.run("txt dosyalarını metin klasörüne taşı")
    assert res_nl.stop_reason == "completed" and res_nl.text == "Hangi klasör?"


# --- Genişletilmiş düz metin araç çağrısı onarımı ---


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "create_directory", "arguments": {"path": "kayit"}},
        {"tool": "create_directory", "args": {"path": "kayit"}},
        {"name": "create_directory", "args": {"path": "kayit"}},
        {"tool": "create_directory", "arguments": {"path": "kayit"}},
        {"name": "create_directory", "parameters": {"path": "kayit"}},
        {"tool_name": "create_directory", "arguments": {"path": "kayit"}},
        {"tool_name": "create_directory", "args": {"path": "kayit"}},
        {"name": "create_directory", "arguments": '{"path": "kayit"}'},
        {"function": {"name": "create_directory", "arguments": '{"path": "kayit"}'}},
        {
            "type": "function",
            "function": {"name": "create_directory", "arguments": {"path": "kayit"}},
        },
    ],
)
async def test_repair_supports_explicitly_named_variants_and_stringified_args(
    tmp_path: Path, payload: dict[str, Any]
) -> None:
    content = json.dumps(payload, ensure_ascii=False)
    loop, _, _ = make(tmp_path, [Completion(content=content), Completion(content="Açıldı.")])
    result = await loop.run("kayit klasörü oluştur")
    assert result.tool_calls == 1 and result.text == "Açıldı."
    assert (tmp_path / "kayit").is_dir()


async def test_repair_supports_zero_arg_calls_tags_arrays_and_harmony(tmp_path: Path) -> None:
    from artemis.brain.light_mode import NEED_MORE_TOOLS, repair_tool_call, repair_tool_calls

    registry = discover_tools()
    offered = {"list_files", "create_directory", "move_files", NEED_MORE_TOOLS}

    # Geriye uyumlu repair_tool_call sıfır argümanlı çağrıları onarır.
    c1 = repair_tool_call('{"name": "list_files"}', registry, offered)
    assert c1 is not None and c1.name == "list_files" and c1.arguments == {}
    c2 = repair_tool_call('{"name": "need_more_tools"}', registry, offered)
    assert c2 is not None and c2.name == NEED_MORE_TOOLS and c2.arguments == {}
    # Zorunlu argümanı olan araç boş argümanla onarılmaz.
    assert repair_tool_call('{"name": "delete_file"}', registry, offered | {"delete_file"}) is None

    # Çoklu <tool_call> blokları.
    tags = (
        '<tool_call>\n{"name": "create_directory", "arguments": {"path": "metin"}}\n</tool_call>\n'
        '<tool_call>\n{"name": "move_files", "arguments": {"destination_dir": "metin", '
        '"pattern": "*.txt"}}\n</tool_call>'
    )
    tag_calls = repair_tool_calls(tags, registry, offered)
    assert [c.name for c in tag_calls] == ["create_directory", "move_files"]

    # Çitli JSON dizisi.
    arr = (
        '```json\n'
        '[{"name": "create_directory", "arguments": {"path": "metin"}}, '
        '{"tool": "list_files", "args": {}}]\n'
        '```'
    )
    arr_calls = repair_tool_calls(arr, registry, offered)
    assert [c.name for c in arr_calls] == ["create_directory", "list_files"]

    # Fonksiyon sözdizimi ve Harmony sızıntısı.
    for text in (
        'create_directory({"path": "kayit"})',
        'functions.create_directory({"path": "kayit"})',
        '<|channel|>commentary to=functions.create_directory '
        '<|constrain|>json<|message|>{"path": "kayit"}<|call|>',
        'to=functions.create_directory {"path": "kayit"}',
    ):
        calls = repair_tool_calls(text, registry, offered)
        assert len(calls) == 1 and calls[0].name == "create_directory"
        assert calls[0].arguments == {"path": "kayit"}
    empty_fn = repair_tool_calls("list_files()", registry, offered)
    assert len(empty_fn) == 1 and empty_fn[0].name == "list_files" and empty_fn[0].arguments == {}

    # Döngü içinde çoklu <tool_call> tek adımda çalıştırılır ve MAX_REPAIRS korunur.
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    loop, _, _ = make(tmp_path, [Completion(content=tags), Completion(content="Taşındı.")])
    res = await loop.run("txt dosyalarını metin klasörüne taşı, yoksa oluştur")
    assert res.tool_calls == 2 and (tmp_path / "metin" / "a.txt").read_text(encoding="utf-8") == "A"


@pytest.mark.parametrize(
    "content",
    [
        '{"name": "list_files", "arguments": {}, "extra": 1}',
        '{"name": "create_directory", "arguments": "[1, 2]"}',
        '{"name": "create_directory", "arguments": "bozuk{"}',
        '[{"name": "list_files", "arguments": {}}, {"name": "mail_send", "arguments": {}}]',
        '[{"name": "list_files", "arguments": {}}, 2]',
        'Ön metin <tool_call>{"name": "list_files", "arguments": {}}</tool_call>',
        'mail_send({"to": "a@b.co"})',
        'to=functions.delete_file {"path": "a.txt"}',
        'to=functions.create_directory sonra {"path": "kayit"}',
        'Şunu çalıştırabilirsin: to=functions.create_directory {"path": "kayit"}',
        '{"path": "a.txt", "content": "x"}',
    ],
)
async def test_repair_strictly_rejects_malformed_mixed_or_unoffered_calls(
    tmp_path: Path, content: str
) -> None:
    loop, _, approvals = make(tmp_path, [Completion(content=content)])
    result = await loop.run("a.txt dosyasını oku")
    assert result.tool_calls == 0 and approvals == [] and result.text == content


async def test_repair_caps_at_max_repairs_per_turn(tmp_path: Path) -> None:
    c = '{"name": "list_files", "arguments": {}}'
    loop, _, _ = make(tmp_path, [
        Completion(content=c),
        Completion(content='{"name": "read_file", "arguments": {"path": "a.txt"}}'),
        Completion(content=c),
    ])
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    result = await loop.run("a.txt dosyasını oku")
    # İlk iki onarım çalışır, üçüncüde MAX_REPAIRS (2) dolduğu için metin olarak kalır.
    assert result.tool_calls == 2
    assert result.text == c
    assert [e["event"] for e in audit_events(tmp_path)].count("light_mode_repair") == 2


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("şu dosyayı sil", True),
        ("bunu sil", True),
        ("su dosyayi sil", True),
        ("bu klasörü temizle", True),
        ("Şunu sil gitsin.", True),
        ("Onu kapat.", True),
        ("Dosyayı oku.", True),
        ("Dosyanın adını değiştir.", True),
        ("Dosyayı oraya taşı.", True),
        ("Şunu klasöre taşı.", True),
        ("Dosyayı klasöre taşı.", True),
        ("Dosyaları oraya taşı.", True),
        ("Onu bir klasöre koy.", True),
        ("move the file to a folder", True),
        ("Aç.", True),
        ("delete it", True),
        ("close it", True),
        ("read the file", True),
        ("duraklat", False),
        ("Discord'u aç", False),
        ("yapilacaklar.txt dosyasını oku", False),
        ("plan.txt'yi yedek klasörüne taşı", False),
        ("rapor.txt dosyasını arsiv klasörüne taşı", False),
        ("dosyaları listele", False),
        ("a.txt dosyasını sil", False),
        ("eski logları temizle", False),
        ("bu klasördeki txt dosyalarını sil", False),
    ],
)
def test_ambiguous_target_patterns(text: str, flagged: bool) -> None:
    from artemis.brain.light_mode import ambiguous_target

    assert ambiguous_target(text) is flagged


def test_needs_nudge_false_when_ambiguous_target() -> None:
    from artemis.brain.light_mode import LightState, needs_nudge

    light = LightState(groups=["files"], names={"list_files", "delete_file"}, ambiguous_target=True)
    assert needs_nudge(light, "bu klasörü temizle", "Hangi klasörü temizleyeyim?", 0) is False


async def test_ambiguous_delete_is_not_run_and_model_is_told_to_ask(tmp_path: Path) -> None:
    # ft29/ft30 belirsiz silme: hedefsiz istekte silme kapıya ve onaya hiç gitmez.
    from artemis.brain.light_mode import AMBIGUOUS_TARGET_MESSAGE

    (tmp_path / "a.txt").write_text("birinci\n", encoding="utf-8")
    loop, provider, approvals = make(
        tmp_path,
        [tool_call("delete_file", path="a.txt"), Completion(content="Hangi dosyayı sileyim?")],
    )
    result = await loop.run("şu dosyayı sil")
    assert result.text == "Hangi dosyayı sileyim?"
    assert approvals == []
    assert (tmp_path / "a.txt").exists()
    assert AMBIGUOUS_TARGET_MESSAGE in provider.requests[1][0][-1].content
    assert any(e.get("event") == "light_mode_ambiguous_target" for e in audit_events(tmp_path))


@pytest.mark.parametrize(
    ("text", "tool", "args"),
    [
        ("Onu kapat.", "close_application", {"name": "Brave"}),
        ("Dosyayı oku.", "read_file", {"path": "a.txt"}),
        ("Dosyayı oku.", "list_files", {}),
        ("Dosyayı klasöre taşı.", "create_directory", {"path": "arsiv"}),
    ],
)
async def test_ambiguous_non_destructive_calls_are_blocked_before_gate(
    tmp_path: Path, text: str, tool: str, args: dict[str, Any]
) -> None:
    from artemis.brain.light_mode import AMBIGUOUS_TARGET_MESSAGE

    (tmp_path / "a.txt").write_text("birinci\n", encoding="utf-8")
    loop, provider, approvals = make(
        tmp_path,
        [
            Completion(tool_calls=[ToolCall(id="c1", name=tool, arguments=args)]),
            Completion(content="Hangisi?"),
        ],
    )
    result = await loop.run(text)
    assert result.text == "Hangisi?"
    assert approvals == []
    assert AMBIGUOUS_TARGET_MESSAGE in provider.requests[1][0][-1].content
    assert any(e.get("event") == "light_mode_ambiguous_target" for e in audit_events(tmp_path))


async def test_ambiguous_target_clears_when_history_present(tmp_path: Path) -> None:
    from artemis.brain.conversation import ContextWindow

    (tmp_path / "a.txt").write_text("birinci\n", encoding="utf-8")
    past = [
        Message(role="user", content="a.txt dosyasını oku"),
        Message(role="assistant", content="İçerik: birinci"),
    ]
    window = ContextWindow(
        messages=past, turns=1, shortened_outputs=0, dropped_turns=0, estimated_tokens=10
    )
    loop, _, approvals = make(
        tmp_path,
        [tool_call("delete_file", path="a.txt"), Completion(content="Silinmedi.")],
    )
    await loop.run("Onu sil", window)
    assert approvals == [("delete_file", {"path": "a.txt"})]


async def test_named_delete_still_reaches_the_gate(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("birinci\n", encoding="utf-8")
    loop, _, approvals = make(
        tmp_path, [tool_call("delete_file", path="a.txt"), Completion(content="Silinmedi.")]
    )
    await loop.run("a.txt dosyasını sil")
    assert approvals == [("delete_file", {"path": "a.txt"})]


_SCREEN_REQUEST = "tarayıcıyı aç ve youtube a gir, oradan rastgele bir videoya tıkla"


def _screen_light() -> Any:
    from artemis.brain.light_mode import LightState, route_groups

    return LightState(groups=route_groups(_SCREEN_REQUEST), names=None)


def _screen_check(
    light: Any, answer: str, succeeded: list[str], text: str = _SCREEN_REQUEST
) -> bool:
    from artemis.brain.light_mode import needs_completion_check

    return needs_completion_check(
        light, text, answer, calls=4, succeeded_tools=succeeded, incomplete_file_op=False,
        denied=False, streamed=False, has_steps_left=True,
    )


def test_screen_check_catches_window_only_false_claim() -> None:
    """2026-12-14 gerçek turu: yalnız pencere araçları çalıştı, model tıkladım gibi anlattı."""
    from artemis.brain.light_mode import completion_check_message

    light = _screen_light()
    answer = "YouTube penceresi açık, rastgele bir videoya tıklamışsın."
    done = ["open_application", "window_list", "window_control"]
    assert _screen_check(light, answer, done)
    assert light.check_kind == "screen"
    assert "computer_use" in completion_check_message(light)


def test_screen_check_skips_when_computer_use_ran_or_no_click_intent() -> None:
    answer = "Tamamlandı."
    assert not _screen_check(_screen_light(), answer, ["open_application", "computer_use"])
    assert not _screen_check(_screen_light(), answer, ["open_application"], "tarayıcıyı aç")


def test_screen_check_skips_clarifying_answer_and_runs_once() -> None:
    light = _screen_light()
    assert not _screen_check(light, "Hangi videoya tıklamamı istersin?", ["open_application"])
    light.completion_checked = True
    assert not _screen_check(light, "Açtım.", ["open_application"])


def test_screen_click_task_drops_web_search_and_media_check_fires() -> None:
    from artemis.brain.light_mode import route_tools

    names = route_tools("youtube'da rastgele bir video aç") or set()
    assert "web_search" not in names and "computer_use" in names
    assert "web_search" in (route_tools("google'da hava durumuna bak") or set())
    text = "spotify'ı aç ve bir şarkı çal"
    from artemis.brain.light_mode import LightState, completion_check_message, route_groups

    light = LightState(groups=route_groups(text), names=None)
    assert _screen_check(light, "Spotify açıldı.", ["open_application"], text)
    assert light.check_kind == "media" and "media_control" in completion_check_message(light)


def test_click_task_rejects_web_search_and_refuses_expansion() -> None:
    from artemis.brain.light_mode import LightState, intercept, route_tools

    text = "youtube'da rastgele bir video aç"
    from artemis.brain.light_mode import route_groups

    light = LightState(groups=route_groups(text), names=route_tools(text))
    for name in ("web_search", "need_more_tools"):
        result = intercept(light, ToolCall(id="x", name=name, arguments={}))
        assert result is not None and "computer_use" in result[0].message
    assert light.names is not None and not light.expanded


@pytest.mark.parametrize("text", [
    "bilgisayarı kullanarak tarayıcıda açık olan animeyi açar mısın?",
    "tamam en sağdan 5. sekmeyi aç",
    "whatsapp ta ayşe sohbetini açıp, görüntülü ara",
])
def test_in_window_requests_offer_computer_use_without_alias_or_search(text: str) -> None:
    # 2026-12-21 gerçek turları: araç sunulmuyor ya da takma ad/arama araçları dikkat dağıtıyordu.
    from artemis.brain.light_mode import route_tools

    names = route_tools(text) or set()
    assert "computer_use" in names
    assert not names & {"web_search", "app_alias_remember", "app_alias_forget"}


def test_screen_claim_is_flagged_only_when_the_step_was_not_done() -> None:
    from artemis.brain.light_mode import LightState, route_groups, screen_task_unverified

    text = "tamam en sağdan 5. sekmeyi aç"
    light = LightState(groups=route_groups(text), names=None)
    done = ["window_list", "window_control"]
    assert screen_task_unverified(light, text, "5. sekme şu anda ön planda.", done)
    assert not screen_task_unverified(light, text, "5. sekme açık.", [*done, "computer_use"])
    assert not screen_task_unverified(light, text, "Sekmeyi açamadım.", done)
    assert not screen_task_unverified(light, "tarayıcıyı aç", "Brave açıldı.", done)


async def test_retry_keeps_the_screen_task_and_flags_a_false_claim(tmp_path: Path) -> None:
    from artemis.brain.conversation import ContextWindow

    past = [Message(role="user", content="youtube'da rastgele bir videoya tıkla"),
            Message(role="assistant", content="Tıkladım.")]
    window = ContextWindow(messages=past, turns=1, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1)
    loop, provider, _ = make(tmp_path, [Completion(content="Video şu anda oynuyor.")] * 4)
    result = await loop.run("tamam tekrar dene", window)
    names = {d.name for d in provider.requests[0][1]}
    assert "computer_use" in names and "web_search" not in names
    assert "tamamlanmadı" in result.text
    assert "screen_claim_note" in [e["event"] for e in audit_events(tmp_path)]


async def test_follow_up_without_group_words_inherits_previous_groups(tmp_path: Path) -> None:
    # "Onu oku bakalım." hiçbir gruba uymuyordu; yalnız saat aracı sunulunca model dosyayı
    # okuyamıyordu (heldout2 h2_cok_tur_c). Önceki isteğin grubu devralınır.
    from artemis.brain.conversation import ContextWindow

    past = [Message(role="user", content="tarifler klasöründe ne var?"),
            Message(role="assistant", content="Yalnız mercimek.txt var.")]
    window = ContextWindow(messages=past, turns=1, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1)
    loop, provider, _ = make(tmp_path, [Completion(content="tamam")])
    await loop.run("Onu oku bakalım.", window)
    names = {d.name for d in provider.requests[0][1]}
    assert "read_file" in names
    assert "delete_file" not in names  # yıkıcı araç devralınan grupla gelmez

    fresh, fresh_provider, _ = make(tmp_path, [Completion(content="tamam")])
    await fresh.run("Onu oku bakalım.")
    assert "read_file" not in {d.name for d in fresh_provider.requests[0][1]}


async def test_compound_request_is_finished_after_first_step(tmp_path: Path) -> None:
    # "A'yı aç sonra B'yi aç": model ilk işten sonra "ona da ekleyeyim mi?" diye duruyordu
    # (gercek kümesi g_bilesik_a). Bir kez bitirme denetimi istenir.
    loop, provider, _ = make(tmp_path, [
        Completion(tool_calls=[ToolCall(id="c1", name="open_application",
                                        arguments={"name": "Visual Studio Code"})]),
        Completion(content="VS Code açıldı. Spotify'ı da açmamı ister misin?"),
        Completion(content="tamam"),
    ])
    await loop.run("vs codeu aç sonra spotifyı da aç")
    assert len(provider.requests) == 3
    last_user = [m for m in provider.requests[2][0] if m.role == "user"][-1].content
    assert "tüm parçalarını" in last_user


async def test_single_create_with_content_is_not_rechecked(tmp_path: Path) -> None:
    loop, provider, _ = make(tmp_path, [
        tool_call("create_file", path="a.txt", content="x"),
        Completion(content="a.txt oluşturuldu."),
    ])
    await loop.run("a.txt adında bir dosya oluştur, içine x yaz")
    assert len(provider.requests) == 2


async def test_screen_task_is_started_by_code_when_the_model_only_claims_it(tmp_path: Path) -> None:
    # 2026-12-23 ölçümü: model uygulamayı açıp "yaptım" diyor, `computer_use` hiç çağrılmıyordu.
    loop, _provider, _ = make(tmp_path, [Completion(content="Sekmeyi açtım.")] * 4)
    await loop.run("tarayıcıda en sağdan 3. sekmeyi aç")
    calls = [e for e in audit_events(tmp_path) if e["event"] == "light_mode_repair"]
    assert [(c["tool"], c["arguments"]) for c in calls] == [
        ("computer_use", {"goal": "tarayıcıda en sağdan 3. sekmeyi aç"})
    ]


async def test_screen_task_is_not_forced_without_an_explicit_request(tmp_path: Path) -> None:
    loop, _provider, _ = make(tmp_path, [Completion(content="Brave açıldı.")] * 4)
    await loop.run("tarayıcıyı aç")
    assert "light_mode_repair" not in [e["event"] for e in audit_events(tmp_path)]


@pytest.mark.parametrize(("text", "forced"), [
    ("en sağdaki sekmeyi aç", True), ("sekmeyi kapatır mısın", True), ("sekmeye geçer misin", True),
    ("ayşe sohbetine gir", True), ("ilk videoya tıklasana", True), ("memoyu görüntülü ara", True),
    ("sakın sekmeyi açma", False), ("neden sekmeyi kapattın", False), ("sekmeyi açtın mı", False),
    ("az önce sekmeyi kapattım", False), ("sekmeyi kapatırsan ne olur", False),
    ("görüntülü ara dedim neden yapmadın", False), ("tıklama", False),
    # Umut'un 2026-12-24 turları: araç adı söylendi, fiil yanlış yazıldı.
    ("computer use kullanarak tarayıcıda açık olan en sağdan 4. sekmeye tıkal", True),
    ("bilgisayarı kullanarak tarayıcıda açık olan en sağdan 4. sekmeye tıkla", True),
    ("computer use ile ypa", False), ("computer use nedir", False),
    ("computer use ile neler yapabilirsin", False), ("computer use ile sakın tıklama", False),
    ("animeyi başlatsana", True), ("brave de açık olan ekranda şimdi izle", True),
    ("tarayıcıda açık olan animeyi başlat", True), ("tamam başlat animeyi", True),
    ("bölümü oynatır mısın", True), ("animeyi başlatma", False), ("animeyi durdur", False),
    ("videoyu oynat", False), ("neden animeyi başlatmadın", False),
])
def test_code_starts_screen_work_only_for_an_explicit_request(text: str, forced: bool) -> None:
    from artemis.brain.light_mode import LightState, forced_screen_call

    light = LightState(groups=("screen_computer",), names=None)
    turn = SimpleNamespace(record_steps=[], denied=set())
    assert bool(forced_screen_call(light, text, {"computer_use"}, turn)) is forced
    assert not forced_screen_call(light, text, {"computer_use"}, turn)


@pytest.mark.parametrize("text", [
    "animeyi başlatsana", "brave de açık olan ekranda şimdi izle", "tamam animeyi başlat",
    "tarayıcıda açık olan animeyi başlat", "tarayicida acik olan animeyi baslat",
])
def test_starting_the_anime_on_screen_offers_the_screen_tool(text: str) -> None:
    from artemis.brain.light_mode import route_tools

    names = route_tools(text)
    assert names is not None and "computer_use" in names and "media_control" not in names


_TAB_REQUEST = "brave de açık olan en sağdan 4. sekmeyi aç"


def _screen_calls(tmp_path: Path) -> list[str]:
    return [e["arguments"]["goal"] for e in audit_events(tmp_path)
            if e["event"] == "light_mode_repair" and e["tool"] == "computer_use"]


def test_reading_the_screen_first_does_not_stop_the_forced_screen_call() -> None:
    from artemis.brain.light_mode import LightState, forced_screen_call

    def forced(*names: str, denied: bool = False) -> bool:
        step = SimpleNamespace(tool_calls=[SimpleNamespace(name=n) for n in names])
        light = LightState(groups=["screen_computer"], names=None)
        turn = SimpleNamespace(record_steps=[step], denied={"x"} if denied else set())
        return bool(forced_screen_call(light, _TAB_REQUEST, {"computer_use"}, turn))

    assert forced("window_list", "window_control", "screen_read")
    assert not forced("window_control", denied=True)
    assert not forced("computer_use") and not forced("screen_read", "read_file")


@pytest.mark.parametrize("follow_up", ["computer use ile ypa", "bilgisayarı kullanarak yap"])
async def test_naming_only_the_tool_continues_the_previous_request(
    tmp_path: Path, follow_up: str
) -> None:
    from artemis.brain.conversation import ContextWindow

    past = [Message(role="user", content=_TAB_REQUEST),
            Message(role="assistant", content="Önce pencere listesine bakmam gerekiyor.")]
    window = ContextWindow(messages=past, turns=1, shortened_outputs=0, dropped_turns=0,
                           estimated_tokens=1)
    loop, _provider, _ = make(tmp_path, [Completion(content="YPA penceresini açtım.")] * 4)
    await loop.run(follow_up, window)
    assert _screen_calls(tmp_path) == [_TAB_REQUEST]


async def test_naming_only_the_tool_without_history_starts_nothing(tmp_path: Path) -> None:
    loop, _provider, _ = make(tmp_path, [Completion(content="Ne yapayım?")] * 4)
    await loop.run("computer use ile yap")
    assert _screen_calls(tmp_path) == []


async def test_code_starts_screen_work_even_when_the_budget_dropped_the_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from artemis.brain import agent_loop
    from artemis.brain.context_budget import BudgetFit

    def drop_all(_messages: Any, definitions: Any, *_a: Any, **_k: Any) -> BudgetFit:
        kept = [d for d in definitions if d.name == "current_time"]
        return BudgetFit(tools=kept, trimmed=True, estimated_before=6000, estimated_after=4000,
                         window=6144)

    monkeypatch.setattr(agent_loop, "fit_tools_to_context", drop_all)
    loop, provider, _ = make(tmp_path, [Completion(content="Sekmeyi açtım.")] * 4)
    await loop.run(_TAB_REQUEST)
    assert "computer_use" not in {d.name for d in provider.requests[0][1]}
    assert _screen_calls(tmp_path) == [_TAB_REQUEST]
