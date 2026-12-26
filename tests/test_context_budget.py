"""Bağlam bütçesi koruyucusu: genişletmede daraltma, taşmada ön ret ve denetim."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from artemis.brain.agent_loop import AgentLoop
from artemis.brain.context_budget import (
    DROPPED_TOOL_OUTPUT,
    GROUP_PRIORITY,
    drop_old_tool_outputs,
    estimate_messages_tokens,
    estimate_request_tokens,
    estimate_tool_tokens,
    fit_tools_to_context,
    output_reserve,
)
from artemis.brain.conversation import CHARS_PER_TOKEN, ContextWindow
from artemis.brain.errors import ContextWindowExceededError
from artemis.brain.light_mode import ALWAYS_TOOLS, NEED_MORE_TOOLS, TOOL_GROUPS
from artemis.brain.models import Completion, Message, ToolCall
from artemis.config.settings import ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolDefinition, ToolResult
from artemis.tools.registry import ToolRegistry, discover_tools


class _Recorder:
    def __init__(self, responses: list[Completion]) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[list[Message], list[ToolDefinition]]] = []

    async def complete(
        self,
        messages: list[Message],
        tools: list[ToolDefinition],
        *,
        timeout: float,
        stream: Any = None,
    ) -> Completion:
        self.requests.append(([m.model_copy(deep=True) for m in messages], list(tools)))
        return self.responses.pop(0)


def _local_6k() -> ModelConfig:
    return ModelConfig(
        provider="ollama",
        model="artemis-4b:latest",
        input_per_million=Decimal("0"),
        output_per_million=Decimal("0"),
        context_window=6144,
    )


def _make_loop(
    tmp_path: Path,
    responses: list[Completion],
    *,
    model: ModelConfig | None = None,
    max_output_tokens: int = 1024,
    registry: ToolRegistry | None = None,
) -> tuple[AgentLoop, _Recorder, Settings]:
    models = {"m": model} if model is not None else {}
    settings = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        models=models,
        primary_model="m" if model is not None else "",
        max_output_tokens=max_output_tokens,
    )
    context = ToolContext(
        workspace=tmp_path, settings=settings, audit=AuditLog(settings.audit_path)
    )
    provider = _Recorder(responses)
    loop = AgentLoop(
        provider, SafetyGate(registry or discover_tools()), context, lambda *_: False
    )
    return loop, provider, settings


def _audits(settings: Settings) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in settings.audit_path.read_text(encoding="utf-8").splitlines()
    ]


def test_group_priority_covers_every_tool_group_once() -> None:
    assert len(GROUP_PRIORITY) == len(set(GROUP_PRIORITY))
    assert set(GROUP_PRIORITY) == set(TOOL_GROUPS)


def test_output_reserve_is_capped_sensibly() -> None:
    assert output_reserve(6144, 1024) == 1024
    assert output_reserve(6144, 8192) == 1536
    assert output_reserve(32768, 16000) == 4096


async def test_need_more_tools_expansion_trims_with_history_routing_and_audits(
    tmp_path: Path,
) -> None:
    secret_phrase = "gizli-sohbet-icerigi-9988"
    past = [
        Message(role="user", content=f"yarın 9'da beni hatırlat ({secret_phrase})"),
        Message(role="assistant", content="Tamam."),
    ]
    window = ContextWindow(
        messages=past, turns=1, shortened_outputs=0, dropped_turns=0, estimated_tokens=20
    )
    loop, provider, settings = _make_loop(
        tmp_path,
        [
            Completion(tool_calls=[ToolCall(id="c1", name=NEED_MORE_TOOLS, arguments={})]),
            Completion(content="Tamam."),
        ],
        model=_local_6k(),
    )

    result = await loop.run("bunu hallet", window)
    assert result.stop_reason == "completed"
    assert len(provider.requests) == 2

    first_tools = {tool.name for tool in provider.requests[0][1]}
    # Grup çıkmayan takip isteği önceki isteğin grubunu devralır (heldout2 h2_cok_tur_c).
    assert set(ALWAYS_TOOLS) | {NEED_MORE_TOOLS, "reminder_create"} <= first_tools
    assert len(first_tools) < len(discover_tools().definitions())

    second_messages, second_tools = provider.requests[1]
    second_names = {tool.name for tool in second_tools}
    all_defs = discover_tools().definitions()
    assert len(second_tools) < len(all_defs)
    # Son geçmişteki hatırlatma niyetinden yönlendirilen grup öncelikle korunur.
    assert "reminder_create" in second_names
    assert (
        estimate_request_tokens(second_messages, second_tools) + output_reserve(6144, 1024)
        <= 6144
    )

    trim_events = [e for e in _audits(settings) if e["event"] == "tool_budget_trim"]
    assert len(trim_events) == 1
    ev = trim_events[0]
    assert ev["model"] == "artemis-4b:latest"
    assert ev["window"] == 6144
    assert ev["kept_tools"] == len(second_tools)
    assert ev["estimated_tokens"] > 6144 - output_reserve(6144, 1024)
    assert secret_phrase not in json.dumps(ev, ensure_ascii=False)


async def test_need_more_tools_expansion_without_routing_follows_group_priority(
    tmp_path: Path,
) -> None:
    loop, provider, _ = _make_loop(
        tmp_path,
        [
            Completion(tool_calls=[ToolCall(id="c1", name=NEED_MORE_TOOLS, arguments={})]),
            Completion(content="Merhaba."),
        ],
        model=_local_6k(),
    )
    result = await loop.run("merhaba")
    assert result.stop_reason == "completed"
    second_messages, second_tools = provider.requests[1]
    second_names = {tool.name for tool in second_tools}
    assert len(second_tools) < len(discover_tools().definitions())
    assert TOOL_GROUPS[GROUP_PRIORITY[0]] <= second_names
    assert (
        estimate_request_tokens(second_messages, second_tools) + output_reserve(6144, 1024)
        <= 6144
    )


async def test_known_overflow_fails_before_calling_provider(tmp_path: Path) -> None:
    huge = "çok uzun konuşma geçmişi " * 1200  # ~30.000 karakter (~10.000 token) > 6144
    window = ContextWindow(
        messages=[
            Message(role="user", content=huge),
            Message(role="assistant", content="tamam"),
        ],
        turns=1,
        shortened_outputs=0,
        dropped_turns=0,
        estimated_tokens=10000,
    )
    loop, provider, settings = _make_loop(
        tmp_path, [Completion(content="çağrılmamalı")], model=_local_6k()
    )
    result = await loop.run("merhaba", window)
    assert provider.requests == []
    assert result.stop_reason == "provider_error"
    assert result.error_type == ContextWindowExceededError.__name__
    assert "bağlam penceresini aşıyor" in result.text
    assert "6144" in result.text
    assert any(
        e["event"] == "provider_error" and e["error_type"] == "ContextWindowExceededError"
        for e in _audits(settings)
    )


async def test_model_without_context_window_keeps_todays_behaviour(tmp_path: Path) -> None:
    huge = "uzun geçmiş " * 3000
    window = ContextWindow(
        messages=[Message(role="user", content=huge), Message(role="assistant", content="ok")],
        turns=1,
        shortened_outputs=0,
        dropped_turns=0,
        estimated_tokens=12000,
    )
    # Model tanımı yok -> bağlam koruyucusu devreye girmez, tam araç seti gider.
    loop, provider, settings = _make_loop(tmp_path, [Completion(content="tamam")], model=None)
    result = await loop.run("merhaba", window)
    assert result.stop_reason == "completed"
    assert len(provider.requests[0][1]) == len(discover_tools().definitions())
    assert not any(e["event"] == "tool_budget_trim" for e in _audits(settings))

    # context_window=None olan nesne de bugünkü davranışı korur.
    all_defs = discover_tools().definitions()
    fit = fit_tools_to_context(
        [Message(role="user", content=huge)],
        all_defs,
        SimpleNamespace(model="x", context_window=None),  # type: ignore[arg-type]
        max_output_tokens=1024,
    )
    assert fit.trimmed is False
    assert len(fit.tools) == len(all_defs)


class _EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _McpCrmLookup(BaseTool):
    name = "mcp_crm_lookup"
    description = "CRM müşteri kaydını sorgular."
    args_model = _EmptyArgs
    risk = Risk.READ_ONLY

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        return ToolResult(success=True, status="ok", message="tamam")


async def test_need_more_tools_expansion_keeps_external_mcp_tool_on_6k_model(
    tmp_path: Path,
) -> None:
    registry = discover_tools().copy()
    registry.register(_McpCrmLookup)
    assert _McpCrmLookup.name not in frozenset().union(*TOOL_GROUPS.values())

    loop, provider, _ = _make_loop(
        tmp_path,
        [
            Completion(tool_calls=[ToolCall(id="c1", name=NEED_MORE_TOOLS, arguments={})]),
            Completion(content="Tamam."),
        ],
        model=_local_6k(),
        registry=registry,
    )
    result = await loop.run("CRM kaydını sorgula")
    assert result.stop_reason == "completed"
    assert len(provider.requests) == 2

    first_names = {tool.name for tool in provider.requests[0][1]}
    assert first_names == set(ALWAYS_TOOLS) | {NEED_MORE_TOOLS}

    second_messages, second_tools = provider.requests[1]
    second_names = {tool.name for tool in second_tools}
    assert len(second_tools) < len(registry.definitions())
    assert _McpCrmLookup.name in second_names
    assert (
        estimate_request_tokens(second_messages, second_tools) + output_reserve(6144, 1024)
        <= 6144
    )


def test_external_tools_prefer_name_and_description_match_when_budget_is_tight() -> None:
    padding_tools = [
        ToolDefinition(
            name=f"mcp_padding_{index:02d}",
            description="Alakasız dış eklenti aracı. " + ("x" * 600),
            parameters={"type": "object", "properties": {}},
            risk=Risk.READ_ONLY,
        )
        for index in range(25)
    ]
    matching_tool = ToolDefinition(
        name="mcp_jira_ticket",
        description="Jira üzerinde yeni görev oluşturur.",
        parameters={"type": "object", "properties": {}},
        risk=Risk.READ_ONLY,
    )
    all_defs = [*discover_tools().definitions(), *padding_tools, matching_tool]
    messages = [Message(role="user", content="Jira görevini oluştur")]

    fit = fit_tools_to_context(
        messages,
        all_defs,
        _local_6k(),
        max_output_tokens=1024,
        user_text="Jira görevini oluştur",
    )
    kept_names = {tool.name for tool in fit.tools}
    assert fit.trimmed is True
    assert "mcp_jira_ticket" in kept_names
    assert len([name for name in kept_names if name.startswith("mcp_padding_")]) < len(
        padding_tools
    )
    assert fit.estimated_after + output_reserve(6144, 1024) <= 6144


def test_routed_group_adds_tools_one_by_one_before_unrelated_groups() -> None:
    all_defs = discover_tools().definitions()
    files_defs = [tool for tool in all_defs if tool.name in TOOL_GROUPS["files"]]
    read_idx = next(i for i, tool in enumerate(files_defs) if tool.name == "read_file")
    prefix_defs = files_defs[: read_idx + 1]

    minimal_cost = sum(
        estimate_tool_tokens(tool) for tool in all_defs if tool.name in ALWAYS_TOOLS
    )
    prefix_cost = sum(estimate_tool_tokens(tool) for tool in prefix_defs)
    files_total_cost = sum(estimate_tool_tokens(tool) for tool in files_defs)
    # Bütçe, files grubunun tamamına yetmeyecek ama file_search..read_file önekine (ve eski
    # hep-ya-da-hiç davranışında araya girebilen küçük ilgisiz gruplara) yetecek kadar dar.
    tool_budget = minimal_cost + prefix_cost + 50
    assert tool_budget < minimal_cost + files_total_cost

    input_budget = 6144 - output_reserve(6144, 1024)
    prompt = "notlar.txt dosyasını oku"
    target_msg_tokens = input_budget - tool_budget
    pad_chars = max(0, (target_msg_tokens - 8) * CHARS_PER_TOKEN - len(prompt))
    messages = [
        Message(role="user", content="a" * pad_chars),
        Message(role="user", content=prompt),
    ]
    assert estimate_messages_tokens(messages) == target_msg_tokens

    fit = fit_tools_to_context(
        messages,
        all_defs,
        _local_6k(),
        max_output_tokens=1024,
        user_text=prompt,
    )
    kept_names = {tool.name for tool in fit.tools}
    assert fit.trimmed is True
    assert "read_file" in kept_names
    assert not (TOOL_GROUPS["files"] <= kept_names)
    # Grubun kendi sırası korunur ve ilgisiz hiçbir grup files araçlarının önüne geçmez.
    kept_files = [tool.name for tool in fit.tools if tool.name in TOOL_GROUPS["files"]]
    assert kept_files[: len(prefix_defs)] == [tool.name for tool in prefix_defs]
    read_pos = [tool.name for tool in fit.tools].index("read_file")
    before_read = {tool.name for tool in fit.tools[:read_pos]}
    assert before_read <= TOOL_GROUPS["files"] | set(ALWAYS_TOOLS)
    assert kept_names - TOOL_GROUPS["files"] - set(ALWAYS_TOOLS) == set()
    assert fit.estimated_after + output_reserve(6144, 1024) <= 6144


async def test_big_history_read_file_keeps_routed_tools_across_agent_loop_steps(
    tmp_path: Path,
) -> None:
    big_past = [
        Message(role="user", content="uzun sohbet geçmişi metni " * 410),
        Message(role="assistant", content="Tamam."),
    ]
    window = ContextWindow(
        messages=big_past, turns=1, shortened_outputs=0, dropped_turns=0, estimated_tokens=3600
    )
    loop, provider, _ = _make_loop(
        tmp_path,
        [
            Completion(tool_calls=[ToolCall(id="c1", name=NEED_MORE_TOOLS, arguments={})]),
            Completion(content="Tamam."),
        ],
        model=_local_6k(),
    )
    result = await loop.run("notlar.txt dosyasını oku", window)
    assert result.stop_reason == "completed"
    assert len(provider.requests) == 2

    first_messages, first_tools = provider.requests[0]
    first_names = {tool.name for tool in first_tools}
    assert "read_file" in first_names
    assert not ((TOOL_GROUPS["files"] - {"delete_file"}) <= first_names)
    assert (
        estimate_request_tokens(first_messages, first_tools) + output_reserve(6144, 1024)
        <= 6144
    )

    second_messages, second_tools = provider.requests[1]
    second_names = {tool.name for tool in second_tools}
    assert "read_file" in second_names
    assert not (TOOL_GROUPS["files"] <= second_names)
    read_pos = [tool.name for tool in second_tools].index("read_file")
    before_read = {tool.name for tool in second_tools[:read_pos]}
    assert before_read <= TOOL_GROUPS["files"] | set(ALWAYS_TOOLS)
    assert (
        estimate_request_tokens(second_messages, second_tools) + output_reserve(6144, 1024)
        <= 6144
    )


def test_old_tool_outputs_are_dropped_whole_until_the_request_fits() -> None:
    # 2026-12-21 gerçek turu: araç çıktıları birikince tur 6185 > 6144 ile bitmişti.
    model = ModelConfig(
        provider="ollama", model="fixture", input_per_million=Decimal(0),
        output_per_million=Decimal(0), context_window=6144,
    )
    big = "x" * int(4000 * CHARS_PER_TOKEN / 2)
    messages = [Message(role="user", content="sekmeyi aç")]
    for number in range(4):
        messages.append(Message(
            role="assistant", content="",
            tool_calls=[ToolCall(id=str(number), name="window_list", arguments={})],
        ))
        messages.append(Message(role="tool", content=big, tool_call_id=str(number)))
    assert drop_old_tool_outputs(messages, [], model, max_output_tokens=1024) >= 1
    outputs = [m.content for m in messages if m.role == "tool"]
    assert outputs[0] == DROPPED_TOOL_OUTPUT and outputs[-1] == big
    assert estimate_request_tokens(messages, []) <= 6144 - output_reserve(6144, 1024)
    before = [m.content for m in messages]
    assert drop_old_tool_outputs(messages, [], model, max_output_tokens=1024) == 0
    assert [m.content for m in messages] == before


@pytest.mark.parametrize("history", [2100, 2400])
def test_screen_request_keeps_computer_use_when_tools_are_trimmed(history: int) -> None:
    # 2026-12-24: `screen_computer` öncelikte sonda olduğu için ilk giden `computer_use` oluyordu.
    from artemis.brain.light_mode import LightState, names_for_groups, route_groups

    def kept(text: str) -> set[str]:
        groups = route_groups(text)
        names = names_for_groups(groups, text)
        light = LightState(groups=groups, names=names)
        definitions = [d for d in discover_tools().definitions() if names and d.name in names]
        messages = [Message(role="system", content="x" * 3600),
                    Message(role="user", content="y" * 4 * history)]
        fit = fit_tools_to_context(
            messages, definitions, _local_6k(), max_output_tokens=1024, user_text=text,
            history_texts=[], light=light,
        )
        assert fit.trimmed
        return {tool.name for tool in fit.tools}

    assert "computer_use" in kept("brave de açık olan en sağdan 4. sekmeyi aç")
    assert "computer_use" not in kept("ekranda ne yazıyor, uygulamaları listele, brave aç")
