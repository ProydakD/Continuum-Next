"""Парный статистический расчёт. Формулы, допустимые границы и допущения — README.md."""

from __future__ import annotations

import math

import numpy as np

from .panel import GOALS, Panel, Series

TAIL = 0.05 / (2 * len(GOALS))
BOOT_SEEDS = (5272501, 5272502)
BOOT_START = 50_000
V_MIN = 64
BETS = np.array([0.999] + [2.0 ** -k for k in range(1, 17)])


def effect(metric: str, pairs: np.ndarray) -> float:
    a, b = pairs.T
    if metric == "I":
        return float(1 - a.mean() / b.mean())
    if metric == "V":
        return -math.expm1(float(np.mean(np.log(a) - np.log(b))))
    return float((a - b).mean())


def log_bets(metric: str, pairs: np.ndarray, theta: float, lower: bool) -> np.ndarray:
    """Логи неотрицательных множителей; каждый имеет ожидание ≤1 при H0."""
    a, b = pairs.T
    if metric == "I":
        residual = (1 - theta) * b - a
        scaled = residual / (2 + theta) if lower else -residual / (2 - 3 * theta)
    elif metric != "V":
        residual = a - b - theta
        scaled = residual / (1 + theta) if lower else -residual / (1 - theta)
    else:
        raise ValueError("unbounded time is not a rate")
    return np.log1p(np.maximum(scaled, -1)[:, None] * BETS)


def rejects(metric: str, totals: np.ndarray, tail: float):
    mass = 0.999 if metric.endswith("_guard") else 0.5
    weights = np.full(len(BETS), (1 - mass) / (len(BETS) - 1))
    weights[0] = mass
    log_e = np.logaddexp.reduce(totals + np.log(weights), axis=-1)
    return log_e >= -math.log(tail)


def bounded_ci(metric: str, pairs: np.ndarray, tail: float = TAIL) -> list[float]:
    # Инверсия монотонных тестов; округление наружу, в том числе у краёв поддержки.
    limits = (-2.0, 2 / 3) if metric == "I" else (-1.0, 1.0)
    interval = []
    for lower in (True, False):
        left, right = limits
        for _ in range(48):
            theta = (left + right) / 2
            sums = log_bets(metric, pairs, theta, lower).sum(axis=0)
            if bool(rejects(metric, sums, tail)) == lower:
                left = theta
            else:
                right = theta
        interval.append(left if lower else right)
    return interval


def resampled_means(rows: np.ndarray, repetitions: int, n: int, seed: int) -> np.ndarray:
    """Частоты одинаковых значений сжимаем, но не меняем веса независимых единиц."""
    values, freq = np.unique(rows, axis=0, return_counts=True)
    rng = np.random.Generator(np.random.PCG64(seed))
    result = np.empty((repetitions, rows.shape[1]))
    batch = max(1, 500_000 // len(values))
    for start in range(0, repetitions, batch):
        block = result[start:start + batch]
        counts = rng.multinomial(n, freq / freq.sum(), size=len(block))
        block[:] = np.einsum("ik,kj->ij", counts, values) / n
    return result


def t_resamples(centered: np.ndarray, repetitions: int, n: int, seed: int) -> np.ndarray:
    moments = np.column_stack((centered, centered**2))
    mu, square = resampled_means(moments, repetitions, n, seed).T
    se = np.sqrt(np.maximum(0, square - mu**2) / (n - 1))
    # Не исключаем вырожденные реплики: ненулевое смещение даёт бесконечный t.
    zero = np.where(mu == 0, 0, np.copysign(np.inf, mu))
    return np.divide(mu, se, out=zero, where=se > 0)


def _bootstrap_ci(metric: str, pairs: np.ndarray, draws: int, seed: int,
                  tail: float) -> list[float] | None:
    a, b = pairs.T
    levels = (tail, 1 - tail)
    if metric == "V":
        logs = np.log(b) - np.log(a)
        mu = logs.mean()
        if len(pairs) < 2 or np.ptp(logs) == 0:
            return None
        t = t_resamples(logs - mu, draws, len(pairs), seed)
        quantiles = np.quantile(t, levels, method="inverted_cdf")[::-1]
        lower, upper = mu - quantiles * logs.std(ddof=1) / math.sqrt(len(pairs))
        if not (np.isfinite([lower, upper]).all() and lower > -700):
            return None
        return [-math.expm1(-lower), -math.expm1(-upper)]
    if metric == "I":
        u, v = resampled_means(pairs, draws, len(pairs), seed).T
        values = 1 - u / v
    else:
        values = resampled_means((a - b)[:, None], draws, len(pairs), seed)[:, 0]
    return np.quantile(values, levels, method="inverted_cdf").tolist()


def bootstrap(metric: str, pairs: np.ndarray, tail: float) -> dict:
    attempts = []
    for factor in (1, 2, 4, 8):
        draws = BOOT_START * factor
        bands = [_bootstrap_ci(metric, pairs, draws, seed, tail) for seed in BOOT_SEEDS]
        attempts.append({"draws_per_seed": draws, "intervals": bands})
        if any(b is None for b in bands):
            break
        low, high = min(x[0] for x in bands), max(x[1] for x in bands)
        delta = max(abs(x - y) for x, y in zip(*bands))
        stable = delta <= max(0.001, 0.05 * (high - low))
        if metric == "V":
            stable &= len({decision(b, GOALS[metric]) for b in bands}) == 1
        if stable and high > low + 1e-14:
            return {"seeds": BOOT_SEEDS, "attempts": attempts, "envelope": [low, high],
                    "status": "stable"}
        if high <= low + 1e-14:
            break
    return {"seeds": BOOT_SEEDS, "attempts": attempts, "envelope": None,
            "status": "unstable_or_degenerate"}


def decision(interval, goal):
    if interval is None:
        return "insufficient"
    if interval[0] >= goal:
        return "meets"
    return "excluded" if interval[1] < goal else "inconclusive"


def estimate(series: Series, descriptive: bool) -> dict:
    metric = series.metric
    tail = 0.025 if descriptive else TAIL
    result = {
        "goal": GOALS[metric], "tail": tail, "n_clusters": len(series.rows),
        "a": series.summary("a"), "b": series.summary("b"),
        "interval": None, "effect": None, "decision": "insufficient",
    }
    if series.unavailable:
        return {**result, "decision": "not_dispatched"}
    pairs = series.pairs
    if metric == "V" and not np.isfinite(pairs).all():
        return {**result, "decision": "incomplete_flow"}
    a, b = pairs.T
    result["different_clusters"] = int(np.count_nonzero(a != b))
    result["effect"] = effect(metric, pairs)
    boot = bootstrap(metric, pairs, tail)
    result["bootstrap"] = boot
    if metric == "V":
        result["method"] = "studentized_log_paired_bootstrap"
        if len(pairs) >= V_MIN:
            result["interval"] = boot["envelope"]
    else:
        result["method"] = "bounded_pair_e_inversion"
        result["interval"] = bounded_ci(metric, pairs, tail)
        lo_a, hi_a = series.range_for("a").T
        lo_b, hi_b = series.range_for("b").T
        sensitivity = [effect(metric, np.column_stack(x)) for x in ((lo_a, hi_b), (hi_a, lo_b))]
        result["missing_extremes"] = sorted(sensitivity)
        result["ceiling_at_observed_baseline"] = float(
            1 - (1 / b.mean() if metric == "I" else b.mean())
        )
    result["decision"] = decision(result["interval"], GOALS[metric])
    result["harm_supported"] = result["interval"][1] < 0 if result["interval"] else None
    return result


def analyze(panel: Panel) -> dict:
    estimates = {s.metric: estimate(s, panel.descriptive) for s in panel.metrics}
    complete = all(e["interval"] is not None for e in estimates.values())
    return {
        **panel.identity, "descriptive": panel.descriptive, "sha256": panel.source_sha256,
        "clusters": panel.n, "weight_per_cluster": 1 / panel.n, "metrics": estimates,
        "statistical_targets_met": (
            all(e["decision"] == "meets" for e in estimates.values())
            if complete and not panel.descriptive else None
        ),
        "requires_external_safety_and_design_checks": True,
    }
