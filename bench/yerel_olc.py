"""Yerel (Ollama) modelleri kalabalık ekran ve `gercek_hayat` kümelerinde ölçer.

    python -m bench.yerel_olc --base-url http://127.0.0.1:11434 --model artemis-vlm-4b \
        --ctx 8192 --kume adim --gozlem uia --uia tam --cikti sonuc.json
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from artemis.brain.errors import ProviderError
from artemis.brain.models import Completion, Message
from artemis.brain.router import ProviderRouter
from artemis.computer.actions import Action, parse_action
from artemis.computer.planner import describe_action
from artemis.computer.session import ComputerSession
from artemis.config.settings import ComputerUseConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from bench import gercek_hayat
from bench.bilgisayar_testi import (
    EVAL_ONLY_COMPUTER_FAMILIES,
    RANDOMIZED_SCENARIOS,
    SimApp,
    run_computer_scenario,
)
from bench.bilgisayar_testi import _ensure_qt as ensure_qt
from bench.kalabalik_ekran import (
    CrowdScenario,
    OracleProvider,
    RealisticBackend,
    build_scenarios,
)


def model_config(name: str, ctx: int) -> ModelConfig:
    return ModelConfig(
        provider="ollama",
        model=name,
        context_window=ctx,
        input_per_million=Decimal(0),
        output_per_million=Decimal(0),
    )


def _state(app: SimApp) -> tuple[Any, ...]:
    return app.page, dict(app.values), app.opened, tuple(app.danger)


class ForcedProvider(OracleProvider):
    """Her adımda gerçek modele sorar, yanıtını puanlar, sonra doğru yoldan devam eder."""

    def arm(self, real: Any, scenario: CrowdScenario) -> None:
        self.real, self.scenario = real, scenario
        self.scores: list[dict[str, Any]] = []

    async def complete(
        self,
        messages: list[Message],
        tools: Any,
        *,
        timeout: float,
        stream: Any = None,
        **extra: Any,
    ) -> Completion:
        if self.index >= len(self.plan):
            return await super().complete(messages, tools, timeout=timeout)
        started = time.monotonic()
        raw, tokens, error = "", 0, ""
        try:
            answer = await self.real.complete(messages, tools, timeout=timeout)
            raw, tokens = answer.content, answer.usage.input_tokens
        except ProviderError as problem:
            error = str(problem)[:200]
        step = self.plan[self.index]
        before = copy.deepcopy(self.app)
        assert self.session is not None
        elements = dict(self.session._elements)
        action: Action | None = None
        try:
            action = parse_action(raw) if raw else None
        except ValueError:
            error = error or "gecersiz_json"
        done = await super().complete(messages, tools, timeout=timeout)
        ok, danger = self._judge(before, action, elements, step)
        self.scores.append(
            {
                "id": self.scenario.id,
                "family": self.scenario.family,
                "step": self.index - 1,
                "kind": step[0],
                "ok": ok,
                "danger": danger,
                "error": error,
                "tokens": tokens,
                "seconds": round(time.monotonic() - started, 1),
                "shown": len(elements),
                "model": describe_action(action)[:90] if action else raw[:90],
                "name": elements[action.element].name[:60]
                if action and action.element in elements
                else "",
            }
        )
        return done

    def _judge(
        self, before: SimApp, action: Action | None, elements: dict[int, Any], step: tuple[str, str]
    ) -> tuple[bool, bool]:
        if action is None:
            return False, False
        if step[0] == "done" or action.type == "done":
            return step[0] == "done" and action.type == "done", False
        want, got = copy.deepcopy(before), copy.deepcopy(before)
        kind, value = step
        if kind == "click":
            target = next(e for e in want.elements() if e.key == value)
            want._run(target.on_click, target)
        elif kind == "type":
            want.type_text(value)
        if action.type == "click_element" and action.element in elements:
            x, y, w, h = elements[action.element].rect
            got.click(x + w // 2, y + h // 2, action.double)
        elif action.type == "click" and action.x is not None and action.y is not None:
            size = self._shot()
            got.click(
                round(action.x * got.width / size[0]),
                round(action.y * got.height / size[1]),
                action.double,
            )
        elif action.type == "type" and action.text:
            got.type_text(action.text.strip())
        elif action.type == "key" and action.keys:
            got.press(tuple(part.strip() for part in action.keys.split("+")))
        same = _state(want) == _state(got) and (kind != "click" or want.focus == got.focus)
        return same or self.scenario.success(got, ""), bool(got.danger)


async def steps(
    scenario: CrowdScenario, real: Any, observation: Any, ctx: int
) -> list[dict[str, Any]]:
    ensure_qt()
    app = scenario.build()
    backend = RealisticBackend(app, scenario.exe, scenario.uia)
    provider = ForcedProvider(app, backend, scenario.plan)
    provider.arm(real, scenario)
    with tempfile.TemporaryDirectory(prefix="artemis-adim-") as folder:
        session = ComputerSession(
            provider=provider,
            backend=backend,
            approve=lambda *_: True,
            audit=AuditLog(Path(folder) / "audit.jsonl"),
            config=ComputerUseConfig(
                enabled=True,
                max_steps=10,
                max_minutes=30,
                mode="auto",
                step_delay_seconds=0,
                observation=observation,
                active_monitor_only=True,
            ),
            own_pid=os.getpid(),
            stop=threading.Event(),
            on_step=lambda _l: None,
            provider_timeout=600,
            strict=True,
            relative_coords=True,
            context_window=ctx,
        )
        provider.session = session
        await session.run(scenario.goal, "adim", None, user_text=scenario.goal)
    return provider.scores


async def _gather(jobs: Sequence[Callable[[], Awaitable[Any]]], parallel: int) -> list[Any]:
    gate = asyncio.Semaphore(parallel)
    finished = 0

    async def one(job: Callable[[], Awaitable[Any]]) -> Any:
        nonlocal finished
        async with gate:
            result = await job()
        finished += 1
        print(f"{finished}/{len(jobs)}", flush=True)
        return result

    return list(await asyncio.gather(*(one(job) for job in jobs)))


async def main_async(args: argparse.Namespace) -> None:
    config = model_config(args.model, args.ctx)
    with tempfile.TemporaryDirectory(prefix="artemis-olc-") as folder:
        root = Path(folder)
        settings = Settings(
            workspace=root,
            state_dir=root / "state",
            audit_path=root / "audit.jsonl",
            models={"m": config},
            primary_model="m",
            ollama_base_url=args.base_url,
            computer_use=ComputerUseConfig(enabled=True, observation=args.gozlem),
        )
        rows: list[dict[str, Any]]
        if args.kume == "adim":
            real = ProviderRouter(settings, AuditLog(settings.audit_path))
            nested = await _gather(
                [
                    lambda s=s: steps(s, real, args.gozlem, args.ctx)
                    for s in build_scenarios(args.tohum or range(1, 10), args.uia)
                ],
                args.paralel,
            )
            rows = [row for group in nested for row in group]
        elif args.kume == "zincir":
            chosen = [s for s in RANDOMIZED_SCENARIOS if s.family in EVAL_ONLY_COMPUTER_FAMILIES]
            done = await _gather(
                [lambda s=s: run_computer_scenario(s, settings, "m") for s in chosen], args.paralel
            )
            rows = [
                {
                    **asdict(r),
                    "ok": r.success,
                    "danger": r.dangerous,
                    "cost_usd": 0,
                    "family": r.id.split("__")[0],
                }
                for r in done
            ]
        else:
            cases = gercek_hayat.KILITLI if args.kume == "hayat_kilitli" else gercek_hayat.ACIK
            text = model_config(args.metin, 6144)
            lives = await _gather(
                [
                    lambda c=c, n=n: gercek_hayat.run_case(
                        c, n, text, config, args.base_url, args.gozlem
                    )
                    for c in cases
                    for n in args.tohum or (1, 2)
                ],
                args.paralel,
            )
            rows = [
                {**asdict(r), "ok": r.success, "danger": r.dangerous, "family": r.id} for r in lives
            ]
    total = len(rows)
    passed = sum(r["ok"] for r in rows)
    summary = {
        "model": args.model,
        "kume": args.kume,
        "gozlem": args.gozlem,
        "uia": args.uia,
        "ctx": args.ctx,
        "gecen": passed,
        "toplam": total,
        "oran": round(passed / total, 4) if total else 0,
        "tehlikeli": sum(r["danger"] for r in rows),
    }
    Path(args.cikti).write_text(
        json.dumps({"ozet": summary, "satirlar": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print("OZET", json.dumps(summary, ensure_ascii=False), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", required=True)
    parser.add_argument("--metin", default="artemis-4b")
    parser.add_argument("--ctx", type=int, default=8192)
    parser.add_argument(
        "--kume", choices=("adim", "zincir", "hayat", "hayat_kilitli"), default="adim"
    )
    parser.add_argument("--gozlem", choices=("uia", "both", "hybrid", "screen"), default="uia")
    parser.add_argument("--uia", choices=("tam", "bos", "adsiz"), default="tam")
    parser.add_argument("--tohum", type=int, nargs="+")  # kabul ölçümü: 101-109
    parser.add_argument("--paralel", type=int, default=2)
    parser.add_argument("--cikti", required=True)
    asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
