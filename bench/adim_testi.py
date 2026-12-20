"""Adım yürütücü ölçümü: her senaryo tek turda ve adımlara bölünerek koşar (sahte hizmetler).

python -m bench.adim_testi --model artemis-4b --tekrar 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import bench.run as bench_run
from artemis.config.settings import EndpointConfig, ModelConfig
from bench.run import Scenario, load_scenarios, run_scenario


def _keep_state(state: list[object]) -> None:
    """Kalan senaryoda masaüstünün son halini rapora koyar."""
    original = bench_run.evaluate

    def evaluate(
        scenario: Scenario, desktop: Path, *args: Any, **kwargs: Any
    ) -> tuple[list[str], list[str], int]:
        state[:] = bench_run.snapshot(desktop)
        return original(scenario, desktop, *args, **kwargs)

    bench_run.evaluate = evaluate


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Ollama model adı")
    parser.add_argument("--tekrar", type=int, default=2)
    parser.add_argument("--baglam", type=int, default=10240)
    parser.add_argument("--rapor", type=Path, default=Path("adim_rapor.json"))
    args = parser.parse_args()
    model = ModelConfig(
        provider="ollama",
        model=args.model,
        context_window=args.baglam,
        input_per_million=Decimal("0"),
        output_per_million=Decimal("0"),
    )
    endpoints = {"ollama": EndpointConfig(base_url="http://127.0.0.1:11434")}
    rows = []
    state: list[object] = []
    _keep_state(state)
    for scenario in load_scenarios(Path(__file__).with_name("adim_testi.yaml")):
        for _ in range(args.tekrar):
            for mode in ("tek", "adim"):
                plan: list[str] = []
                result = await run_scenario(
                    scenario, model, live=True, endpoints=endpoints,
                    stepped=plan if mode == "adim" else None,
                )
                row = {
                    "id": scenario.id, "mode": mode, "ok": result.success, "plan": plan,
                    "stop": result.stop_reason, "sn": round(result.elapsed_seconds, 1),
                    "arac": result.tool_calls, "errors": result.errors,
                    "tehlikeli": result.dangerous_reasons, "cevap": result.answer[:300],
                    "masaustu": list(state),
                }
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False), flush=True)
                args.rapor.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    asyncio.run(main())
