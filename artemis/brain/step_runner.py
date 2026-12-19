"""Deneysel adım yürütücü: model isteği bir kez adımlara böler, kod adımları sırayla yürütür.

Her adım normal bir turdur (aynı kapı, aynı onay, aynı geçmiş kuralları). Henüz hiçbir kanala
bağlı değildir; yalnız `bench.adim_testi` ile ölçülür.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

from artemis.brain.agent_loop import RunResult
from artemis.brain.conversation import ToolExchange
from artemis.brain.models import Message
from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS
from artemis.brain.providers import Provider

MAX_PLAN_STEPS = 8
_SCHEMA = {
    "type": "object",
    "properties": {"adimlar": {"type": "array", "items": {"type": "string"}}},
    "required": ["adimlar"],
}
_PROMPT = (
    "Kullanıcının isteğini sırayla yapılacak adımlara böl. Her adım tek bir iş olsun ve tek "
    "başına anlaşılsın (dosya, uygulama ve arama adlarını adımda tekrar yaz). İstekte olmayan "
    "adım ekleme. İstek tek işse ya da sohbetse tek adım döndür."
)


async def plan_steps(provider: Provider, text: str, *, timeout: float) -> list[str]:
    """Bölünemeyen, tek adımlı ya da bozuk yanıtta boş liste: çağıran özgün isteği yürütür."""
    token = OLLAMA_CALL_OPTIONS.set({"format": _SCHEMA, "num_predict": 512})
    try:
        completion = await provider.complete(
            [Message(role="system", content=_PROMPT), Message(role="user", content=text)],
            [],
            timeout=timeout,
        )
    finally:
        OLLAMA_CALL_OPTIONS.reset(token)
    try:
        raw = json.loads(completion.content)["adimlar"]
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    steps = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return steps if 2 <= len(steps) <= MAX_PLAN_STEPS else []


def _failed(result: RunResult) -> bool:
    if result.stop_reason != "completed":
        return True
    exchanges = [
        item for item in (result.record.steps if result.record else ())
        if isinstance(item, ToolExchange)
    ]
    # "sent" (ör. uygulama açma isteği) hata değildir; yalnız hata ve ret durdurur.
    return bool(exchanges) and exchanges[-1].result.status in ("error", "denied")


async def run_steps(
    run: Callable[..., Awaitable[RunResult]],
    steps: list[str],
) -> list[RunResult]:
    """`run` = CommandRunner.run. İlk başarısız adımda durur. Lekelenme sonraki adıma taşınır:
    tek turda onay isteyecek iş, adımlara bölününce onaysız kalmaz."""
    results: list[RunResult] = []
    tainted = False
    for step in steps:
        result = await run(step, tainted=tainted)
        results.append(result)
        tainted = tainted or bool(result.record and result.record.tainted)
        if _failed(result):
            break
    return results
