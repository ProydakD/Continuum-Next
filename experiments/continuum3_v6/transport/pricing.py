"""Размеры автономной очереди и пересчёт по предоставленному тарифу."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from math import ceil


@dataclass(frozen=True)
class Tariff:
    provider: str
    model: str
    as_of: date
    revision: str
    normal: Decimal     # USD за 10⁶ токенов
    cached: Decimal
    output: Decimal
    per_call: Decimal   # USD за вызов


def reprice(profile: dict, usage: dict, tariff: Tariff) -> Decimal:
    """По usage, не по счёту; только для явно совместимого типа тарифа."""
    if (tariff.provider != profile["provider"] or tariff.model != profile["model"]
            or not tariff.revision or not isinstance(tariff.as_of, date)):
        raise ValueError("unmatched tariff")
    rates = tariff.normal, tariff.cached, tariff.output, tariff.per_call
    if any(not isinstance(p, Decimal) or not p.is_finite() or p < 0 for p in rates):
        raise ValueError("invalid rates")
    if (set(usage) != {"input", "cached", "output"}
            or any(type(n) is not int or n < 0 for n in usage.values())
            or usage["cached"] > usage["input"]):
        raise ValueError("invalid usage")
    return (tariff.per_call + ((usage["input"] - usage["cached"]) * tariff.normal
                               + usage["cached"] * tariff.cached
                               + usage["output"] * tariff.output) / 1_000_000)


def forecast(rows: list[dict]) -> dict:
    """Распределение размера одного видимого пакета, не числа токенов."""
    sizes = sorted(row["visible_bytes"] for row in rows)
    tasks = Counter((r["project"], r["case"], r["arm"], r["repeat"]) for r in rows)
    scenarios = {}
    for label, p in (("low", 10), ("typical", 50), ("high", 95)):
        size = sizes[ceil(len(sizes) * p / 100) - 1] if sizes else None
        scenarios[label] = {"percentile": p, "bytes_per_round": size,
                            "bytes_for_n": len(rows) * size if size is not None else None,
                            "usage_usd": None}
    return {
        "projects": len({r["project"] for r in rows}), "tasks": len(tasks),
        "known_rounds_n": len(rows), "rounds_per_task_histogram":
            {str(k): v for k, v in Counter(tasks.values()).items()},
        "bytes_total": sum(sizes), "scenarios": scenarios,
        "rate_version": None, "invoice_usd": None, "cache_hit_rate": None,
        "notes": "n = known rounds; UTF-8 bytes of canonical visible, before provider adaptation. "
                 "Additional rounds, refusals and retries unknown. "
                 "I,C,O = actual total input, cached subset, billable output tokens per call; "
                 "bytes are not tokens. Endpoint pricing and tokenizer unverified.",
        "cost_if_token_rates_apply":
            "sum_calls(per_call + ((I-C)*normal + C*cached + O*output)/1000000), 0<=C<=I",
    }
