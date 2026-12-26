"""Bağlam bütçesi koruyucusu: bilinen `context_window` sınırına göre araç daraltma ve ön denetim."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from artemis.brain.conversation import CHARS_PER_TOKEN, HISTORY_PREFIX, estimate_tokens
from artemis.brain.errors import context_window_exceeded_error
from artemis.brain.light_mode import (
    ALWAYS_TOOLS,
    NEED_MORE_TOOLS,
    TOOL_GROUPS,
    LightState,
    route_groups,
    wants_screen_action,
)
from artemis.brain.models import Message
from artemis.config.settings import ModelConfig
from artemis.tools.base import ToolDefinition

# Mesaj ve araç şeması JSON zarfı için muhafazakâr sabit paylar (token).
_MESSAGE_OVERHEAD_TOKENS = 4
_TOOL_OVERHEAD_TOKENS = 12
# Çıktı için ayrılan üst sınır: model penceresinin dörtte birini ve 4096'yı aşmaz.
_MAX_OUTPUT_RESERVE = 4096
# Dış (MCP/eklenti) araç ad/açıklama eşleştirme kuralları.
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MIN_MATCH_TOKEN_LEN = 3

# Bağlam bütçesi daraltmasında sabit grup öncelik sırası (günlük asistan kullanım sıklığına göre).
# Tüm TOOL_GROUPS anahtarlarını tam bir kez içerir (test kilitler).
GROUP_PRIORITY: tuple[str, ...] = (
    "files",
    "apps_windows",
    "system_media",
    "web",
    "notes_memory",
    "reminders_calendar_mail",
    "screen_computer",
    "messages",
    "routines_research",
    "code_agent",
    "memory_admin",
)


@dataclass(frozen=True)
class BudgetFit:
    """Bütçe sığdırma sonucu: seçilen araçlar ve içeriksiz denetim ölçüleri."""

    tools: list[ToolDefinition]
    trimmed: bool
    estimated_before: int
    estimated_after: int
    window: int


def output_reserve(context_window: int, max_output_tokens: int) -> int:
    """Çıktı için ayrılacak güvenli token payı; bağlam penceresini boğmayacak biçimde sınırlanır."""
    return min(max(0, max_output_tokens), context_window // 4, _MAX_OUTPUT_RESERVE)


def estimate_tool_tokens(tool: ToolDefinition) -> int:
    """Tek araç şemasının (providers._tool_schemas biçimiyle) muhafazakâr token tahmini."""
    schema = json.dumps(
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return math.ceil(len(schema) / CHARS_PER_TOKEN) + _TOOL_OVERHEAD_TOKENS


def estimate_messages_tokens(messages: Sequence[Message]) -> int:
    """Mesaj listesinin zarf payıyla birlikte muhafazakâr token tahmini."""
    return estimate_tokens(messages) + _MESSAGE_OVERHEAD_TOKENS * len(messages)


def estimate_request_tokens(
    messages: Sequence[Message], tools: Sequence[ToolDefinition]
) -> int:
    """Mesajlar + araç şemaları için toplam tahmini girdi token sayısı."""
    return estimate_messages_tokens(messages) + sum(estimate_tool_tokens(tool) for tool in tools)


def _normalize_tr(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _match_tokens(text: str) -> frozenset[str]:
    """Metinden dış araç eşleştirmesinde kullanılacak küçük harfli sözcük kökleri."""
    raw = f"{_normalize_tr(text)} {text.replace('İ', 'i').lower()}"
    return frozenset(
        token for token in _WORD_RE.findall(raw) if len(token) >= _MIN_MATCH_TOKEN_LEN
    )


def _external_match_score(tool: ToolDefinition, turn_tokens: frozenset[str]) -> tuple[int, int]:
    """Dış (MCP/eklenti) aracın tur metniyle ad ve açıklama eşleşme puanı."""
    if not turn_tokens:
        return (0, 0)

    def _hits(tokens: frozenset[str]) -> int:
        return sum(
            1
            for token in tokens
            if any(
                turn == token or turn.startswith(token) or token.startswith(turn)
                for turn in turn_tokens
            )
        )

    return (_hits(_match_tokens(tool.name)), _hits(_match_tokens(tool.description)))


def _ordered_external_tools(
    definitions: Sequence[ToolDefinition],
    kept_names: set[str],
    grouped_all: frozenset[str],
    combined_text: str,
) -> list[ToolDefinition]:
    """TOOL_GROUPS dışındaki (MCP/eklenti) araçları metin eşleşmesine göre önceliklendirir."""
    external = [
        tool
        for tool in definitions
        if tool.name not in kept_names and tool.name not in grouped_all
    ]
    if not external or not combined_text:
        return external
    turn_tokens = _match_tokens(combined_text)
    if not turn_tokens:
        return external
    return sorted(
        external,
        key=lambda tool: _external_match_score(tool, turn_tokens),
        reverse=True,
    )


DROPPED_TOOL_OUTPUT = (
    "[Eski araç çıktısı bağlam sınırı için kaldırıldı; gerekiyorsa aracı yeniden çağır.]"
)


def drop_old_tool_outputs(
    messages: list[Message],
    definitions: Sequence[ToolDefinition],
    model: ModelConfig | None,
    *,
    max_output_tokens: int,
) -> int:
    """İstek pencereye sığmıyorsa turun eski araç çıktılarını en eskiden başlayarak kaldırır.

    Uzun turda her adım çıktı ekler; önce araçlar kırpılıyor, sonra tur "bağlam aşıldı" hatasıyla
    bitiyordu (2026-12-21). En son araç çıktısı ve kullanıcı/asistan mesajları korunur. Çıktı
    kısaltılmaz, bütün olarak değişir: yarım kalan veri çerçevesi modele talimat gibi gitmesin."""
    window = getattr(model, "context_window", None) if model is not None else None
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return 0
    budget = window - output_reserve(window, max_output_tokens)
    outputs = [i for i, message in enumerate(messages) if message.role == "tool"][:-1]
    dropped = 0
    for index in outputs:
        if estimate_request_tokens(messages, definitions) <= budget:
            break
        if len(messages[index].content) > len(DROPPED_TOOL_OUTPUT):
            messages[index] = messages[index].model_copy(update={"content": DROPPED_TOOL_OUTPUT})
            dropped += 1
    return dropped


def fit_tools_to_context(
    messages: Sequence[Message],
    definitions: Sequence[ToolDefinition],
    model: ModelConfig | None,
    *,
    max_output_tokens: int,
    user_text: str = "",
    history_texts: Sequence[str] | None = None,
    light: LightState | None = None,
) -> BudgetFit:
    """İsteği modelin bağlam penceresine sığdırır; sığmazsa araçları öncelik sırasıyla daraltır.

    Modelin bilinen bir `context_window` değeri yoksa bugünkü davranış korunur.
    En küçük araç seti bile sığmıyorsa sağlayıcıyı çağırmadan `ContextWindowExceededError`
    yükseltilir.
    """
    window = getattr(model, "context_window", None) if model is not None else None
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return BudgetFit(
            tools=list(definitions),
            trimmed=False,
            estimated_before=0,
            estimated_after=0,
            window=0,
        )
    reserve = output_reserve(window, max_output_tokens)
    input_budget = window - reserve
    msg_tokens = estimate_messages_tokens(messages)
    tool_costs = {tool.name: estimate_tool_tokens(tool) for tool in definitions}
    total_before = msg_tokens + sum(tool_costs.values())
    if total_before <= input_budget:
        return BudgetFit(
            tools=list(definitions),
            trimmed=False,
            estimated_before=total_before,
            estimated_after=total_before,
            window=window,
        )

    keep_need_more = light is not None and not light.expanded
    minimal_names = set(ALWAYS_TOOLS) | ({NEED_MORE_TOOLS} if keep_need_more else set())
    kept: list[ToolDefinition] = [
        tool for tool in definitions if tool.name in minimal_names
    ]
    kept_names = {tool.name for tool in kept}
    used = msg_tokens + sum(tool_costs[tool.name] for tool in kept)
    if used > input_budget:
        raise context_window_exceeded_error(
            requested_tokens=used + reserve,
            available_tokens=window,
        )

    if history_texts is None:
        combined_parts = [
            message.content
            for message in messages
            if message.role == "user" and not message.content.startswith(HISTORY_PREFIX)
        ]
        if user_text:
            combined_parts.append(user_text)
    else:
        combined_parts = [*history_texts, user_text]
    combined_text = "\n".join(part for part in combined_parts if part)
    routed = set(route_groups(combined_text))
    routed_groups = [group for group in GROUP_PRIORITY if group in routed]
    fallback_groups = [group for group in GROUP_PRIORITY if group not in routed]

    def _try_add_tool(tool: ToolDefinition) -> bool:
        nonlocal used
        if tool.name in kept_names:
            return False
        cost = tool_costs[tool.name]
        if used + cost <= input_budget:
            kept.append(tool)
            kept_names.add(tool.name)
            used += cost
            return True
        return False

    def _try_add_group(names: frozenset[str], *, allow_partial: bool = False) -> None:
        nonlocal used
        additions = [
            tool
            for tool in definitions
            if tool.name in names and tool.name not in kept_names
        ]
        if not additions:
            return
        cost = sum(tool_costs[tool.name] for tool in additions)
        if used + cost <= input_budget:
            kept.extend(additions)
            kept_names.update(tool.name for tool in additions)
            used += cost
            return
        if allow_partial:
            for tool in additions:
                _try_add_tool(tool)

    # `screen_computer` öncelikte sonda; pencere içi iş istendiğinde ilk kırpılan `computer_use`
    # oluyor ve iş hiç yapılamıyordu (2026-12-24). Tek başına sığıyorsa önce o alınır.
    if light is not None and wants_screen_action(light, user_text):
        for tool in definitions:
            if tool.name == "computer_use":
                _try_add_tool(tool)

    # Niyet eşleşen gruplar bütün olarak sığmazsa, ilgisiz gruplara geçmeden önce kendi
    # sırasıyla tekil araçlar sığdığı kadar eklenir (ör. büyük geçmişte read_file korunur).
    for group in routed_groups:
        _try_add_group(TOOL_GROUPS[group], allow_partial=True)

    # TOOL_GROUPS dışındaki MCP/eklenti araçları yedek yerleşik gruplardan önce değerlendirilir;
    # aksi halde 6144 token gibi küçük pencerede yerleşik gruplar bütçeyi doldurup dış araçları
    # aç bırakır.
    grouped_all: frozenset[str] = frozenset().union(*TOOL_GROUPS.values())
    for tool in _ordered_external_tools(definitions, kept_names, grouped_all, combined_text):
        _try_add_tool(tool)

    for group in fallback_groups:
        _try_add_group(TOOL_GROUPS[group])

    return BudgetFit(
        tools=kept,
        trimmed=len(kept) < len(definitions),
        estimated_before=total_before,
        estimated_after=used,
        window=window,
    )
