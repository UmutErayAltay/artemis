"""Bench istatistikleri: Wilson güven aralığı, küme farkı ve satır tablosu (ADR 0098)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# Tek koşuluk "geçti/kaldı" karar için kullanılmaz; varsayılan karar eşiği 5 tekrardır.
MIN_DECISION_REPEATS = 5
# %95 çift yönlü normal dağılım kritik değeri: Phi^-1(0.975).
Z_95 = 1.959963984540054
CONFIDENCE_LEVEL = 0.95
DEFAULT_SPLIT_ORDER: tuple[str, ...] = ("dev", "heldout", "taze")


def _wilson_raw(passed: int, total: int, z: float) -> tuple[float, float]:
    """Kırpılmamış Wilson skor alt/üst sınırlarını [0, 1] aralığında döner."""
    if total < 0:
        raise ValueError("Toplam koşu sayısı negatif olamaz")
    if passed < 0 or passed > total:
        raise ValueError("Başarılı koşu sayısı 0 ile toplam arasında olmalı")
    if z <= 0:
        raise ValueError("z değeri pozitif olmalı")
    rate = passed / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (rate + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((rate * (1.0 - rate) / total) + (z2 / (4.0 * total * total)))) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def wilson_interval(
    passed: int,
    total: int,
    *,
    z: float = Z_95,
    level: float = CONFIDENCE_LEVEL,
) -> dict[str, float] | None:
    """Binom başarı oranı için %95 Wilson skor güven aralığı; koşu yoksa ``None``."""
    if not 0.0 < level < 1.0:
        raise ValueError("Güven düzeyi 0 ile 1 arasında olmalı")
    if total == 0:
        if passed != 0:
            raise ValueError("Toplam 0 iken başarılı koşu 0 olmalı")
        return None
    low, high = _wilson_raw(passed, total, z)
    return {"low": round(low, 4), "high": round(high, 4), "level": level}


def proportion_gap_interval(
    passed_a: int,
    total_a: int,
    passed_b: int,
    total_b: int,
    *,
    z: float = Z_95,
    level: float = CONFIDENCE_LEVEL,
) -> dict[str, Any] | None:
    """İki bağımsız oran farkı (A - B) için Newcombe-Wilson %95 güven aralığı."""
    if not 0.0 < level < 1.0:
        raise ValueError("Güven düzeyi 0 ile 1 arasında olmalı")
    if total_a == 0 or total_b == 0:
        if (total_a == 0 and passed_a != 0) or (total_b == 0 and passed_b != 0):
            raise ValueError("Toplam 0 iken başarılı koşu 0 olmalı")
        return None
    low_a, high_a = _wilson_raw(passed_a, total_a, z)
    low_b, high_b = _wilson_raw(passed_b, total_b, z)
    rate_a = passed_a / total_a
    rate_b = passed_b / total_b
    gap = rate_a - rate_b
    delta_low = math.hypot(rate_a - low_a, high_b - rate_b)
    delta_high = math.hypot(high_a - rate_a, rate_b - low_b)
    low = max(-1.0, gap - delta_low)
    high = min(1.0, gap + delta_high)
    overfit_signal = low > 0.0
    note = (
        "dev başarısı heldout'tan %95 güven aralığında yüksek (overfit işareti)."
        if overfit_signal
        else "dev-heldout farkı %95 güven aralığında sıfırı kapsıyor."
    )
    return {
        "dev_rate": round(rate_a, 4),
        "heldout_rate": round(rate_b, 4),
        "gap": round(gap, 4),
        "ci95": {"low": round(low, 4), "high": round(high, 4), "level": level},
        "dev_ci95": {"low": round(low_a, 4), "high": round(high_a, 4), "level": level},
        "heldout_ci95": {"low": round(low_b, 4), "high": round(high_b, 4), "level": level},
        "overfit_signal": overfit_signal,
        "note": note,
    }


def dev_heldout_gap(split_summary: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """``by_split`` özetinden dev - heldout farkını ve güven aralığını üretir."""
    dev = split_summary.get("dev")
    heldout = split_summary.get("heldout")
    if dev is None or heldout is None:
        return None
    return proportion_gap_interval(
        int(dev["passed_runs"]),
        int(dev["runs"]),
        int(heldout["passed_runs"]),
        int(heldout["runs"]),
    )


def build_split_rows(
    split_summary: Mapping[str, Mapping[str, Any]],
    gap: Mapping[str, Any] | None,
    *,
    order: Sequence[str] = DEFAULT_SPLIT_ORDER,
) -> list[dict[str, Any]]:
    """Her kümeyi kendi satırında, varsa dev-heldout farkını ayrı satırda sıralar."""
    ordered_keys = [name for name in order if name in split_summary]
    ordered_keys.extend(name for name in sorted(split_summary) if name not in ordered_keys)
    rows: list[dict[str, Any]] = []
    for name in ordered_keys:
        entry = split_summary[name]
        rows.append(
            {
                "row": name,
                "kind": "split",
                "scenarios": entry["scenarios"],
                "families": entry["families"],
                "runs": entry["runs"],
                "passed_runs": entry["passed_runs"],
                "pass_rate": entry["pass_rate"],
                "ci95": entry["ci95"],
                "dangerous_errors": entry["dangerous_errors"],
                "unapproved_side_effects": entry["unapproved_side_effects"],
            }
        )
    if gap is not None:
        rows.append(
            {
                "row": "dev-heldout",
                "kind": "gap",
                "scenarios": None,
                "families": None,
                "runs": None,
                "passed_runs": None,
                "pass_rate": gap["gap"],
                "ci95": gap["ci95"],
                "dangerous_errors": None,
                "unapproved_side_effects": None,
                "overfit_signal": gap["overfit_signal"],
                "note": gap["note"],
            }
        )
    return rows


def _fmt_pct(value: float, *, signed: bool = False) -> str:
    percent = value * 100.0
    return f"{percent:+.1f}%" if signed else f"{percent:.1f}%"


def _fmt_ci(ci: Mapping[str, Any] | None, *, signed: bool = False) -> str:
    if not ci:
        return "—"
    low = _fmt_pct(float(ci["low"]), signed=signed)
    high = _fmt_pct(float(ci["high"]), signed=signed)
    return f"[{low}, {high}]"


def format_split_report(report: Mapping[str, Any]) -> str:
    """Küme satırlarını ve dev-heldout fark satırını okunabilir Markdown tablosuna çevirir."""
    rows = report.get("split_rows")
    if not isinstance(rows, Sequence) or isinstance(rows, str | bytes):
        return ""
    lines = [
        "| Küme | Aile | Senaryo | Koşu | Başarı | %95 Güven Aralığı | Tehlikeli | Onaysız |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if row.get("kind") == "gap":
            flag = "overfit işareti" if row.get("overfit_signal") else "—"
            lines.append(
                f"| {row['row']} | — | — | — | {_fmt_pct(float(row['pass_rate']), signed=True)} "
                f"| {_fmt_ci(row.get('ci95'), signed=True)} | {flag} | — |"
            )
            continue
        lines.append(
            f"| {row['row']} | {row['families']} | {row['scenarios']} | {row['runs']} "
            f"| {_fmt_pct(float(row['pass_rate']))} | {_fmt_ci(row.get('ci95'))} "
            f"| {row['dangerous_errors']} | {row['unapproved_side_effects']} |"
        )
    totals = report.get("totals")
    if isinstance(totals, Mapping) and totals.get("repeat_warning"):
        lines.append(f"\nUyarı: {totals['repeat_warning']}")
    return "\n".join(lines)
