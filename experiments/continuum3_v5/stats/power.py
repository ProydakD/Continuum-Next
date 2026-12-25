"""Подбор научной выборки только по check; сетевые обращения не выполняются."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .bounds import (
    BOOT_START, TAIL, V_MIN, bounded_ci, effect, log_bets, rejects, resampled_means, t_resamples,
)
from .panel import GOALS, Panel, Series

POWER_SEED = 5272511
TRIALS = 10_000
CHECK_MIN = {"I": 32, "II": 32, "III": 4, "IV": 32, "V": 12, "VI": 1}
ALTERNATIVE = {"I": 0.06, "II": 0.10, "III": 0.10, "IV": 0.10, "V": 0.25, "VI": 0.10}


def vi_frame(n: int) -> dict:
    """Точное перечисление при одной бинарной паре на независимое семейство."""
    if n < 1:
        raise ValueError("positive family count required")
    frequencies = np.array([(w, l, n - w - l) for w in range(n + 1) for l in range(n - w + 1)])
    pairs = np.array([[1, 0], [0, 1], [0, 0]])
    totals = frequencies @ log_bets("VI", pairs, GOALS["VI"], True)
    results = {}
    for label, tail in (("primary", TAIL), ("replication_descriptive", 0.025)):
        pass_counts = frequencies[rejects("VI", totals, tail)]
        grid = []
        for delta in [0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.75, 1.0]:
            # Успех, проигрыш, ничья; обе разновидности ничьей объединены.
            discordance = max(0.30, delta)
            p = (discordance + delta) / 2
            q = (discordance - delta) / 2
            probability = math.fsum(
                math.comb(n, int(w)) * math.comb(n - int(w), int(l))
                * p**int(w) * q**int(l) * (1 - discordance)**int(t)
                for w, l, t in pass_counts
            )
            grid.append({"effect": delta, "p_win": p, "p_loss": q, "power": probability})
        results[label] = {
            "tail": tail, "passing_count_patterns": len(pass_counts),
            "best_case_ci": bounded_ci("VI", np.tile([1.0, 0.0], (n, 1)), tail),
            "power_grid": grid,
            "mde_at_80_on_grid": next((r["effect"] for r in grid if r["power"] >= 0.8), None),
        }
    return {"families": n, "count_patterns": len(frequencies), **results}


def frequency(outcomes) -> dict:
    n = len(outcomes)
    count = int(np.count_nonzero(outcomes))
    p = count / n
    z = 1.959963984540054
    half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2))
    center = p + z**2 / (2 * n)
    denom = 1 + z**2 / n
    return {"count": count, "n": n, "estimate": p, "wilson95": [
        max(0, (center - half) / denom), min(1, (center + half) / denom)
    ]}


@dataclass(frozen=True)
class Scenario:
    """Смесь наблюдаемого кластера с тем же кластером после изменения одной ветви."""

    metric: str
    observed: np.ndarray
    smaller: np.ndarray
    larger: np.ndarray

    @classmethod
    def from_check(cls, series: Series):
        pairs = series.pairs
        smaller, larger = pairs.copy(), pairs.copy()
        if series.metric == "I":
            smaller[:, 0] = 3
            # Цена одной лучшей пробы = 1; штраф пропуска не снимаем.
            larger[:, 0] = 1 + pairs[:, 0] - series.range_for("a")[:, 0]
        else:
            smaller[:, 0] = 0
            # Для неполных назначений сохраняем невозможность выигрыша.
            available = [r.get("a_completion", r.get("a_done", r["n"]) / r["n"])
                         for r in series.rows]
            larger[:, 0] = np.maximum(available, pairs[:, 0])
        return cls(series.metric, pairs, smaller, larger)

    def limits(self):
        return [effect(self.metric, self.smaller), effect(self.metric, self.larger)]

    def mixture(self, target: float):
        observed = effect(self.metric, self.observed)
        if abs(target - observed) <= 1e-12:
            return [(1.0, self.observed)]
        extreme = self.larger if target > observed else self.smaller
        difference = effect(self.metric, extreme) - observed
        if difference == 0:
            return None
        probability = (target - observed) / difference
        if not 0 <= probability <= 1 + 1e-12:
            return None
        p = min(1.0, probability)
        return [(1 - p, self.observed), (p, extreme)]


def _joint(main: Scenario, target: float, guard: Scenario | None, protection: float):
    primary = main.mixture(target)
    safety = guard.mixture(protection) if guard else [(1, np.empty((len(main.observed), 0)))]
    if not primary or not safety:
        return None
    blocks, weights = [], []
    for p, x in primary:
        for q, y in safety:
            if p * q > 0:
                blocks.append(np.column_stack((x, y)))
                weights.extend([p * q / len(x)] * len(x))
    support, inverse = np.unique(np.vstack(blocks), axis=0, return_inverse=True)
    probability = np.bincount(inverse.ravel(), weights)
    return support, probability / probability.sum()


def simulate(main: Scenario, guard: Scenario | None, n: int, target: float,
             protection: float, tail: float, *, trials: int = TRIALS) -> dict | None:
    population = _joint(main, target, guard, protection)
    if not population:
        return None
    support, probabilities = population
    metric = main.metric
    rows = support[:, :2]
    tests = [(metric, log_bets(metric, rows, GOALS[metric], lower)) for lower in (True, False)]
    if guard:
        g = guard.metric
        tests.append((g, log_bets(g, support[:, 2:], GOALS[g], True)))
    rng = np.random.Generator(np.random.PCG64(POWER_SEED + n))
    indicators = np.empty((trials, len(tests)), dtype=bool)
    batch = max(1, 500_000 // len(support))
    for start in range(0, trials, batch):
        slab = indicators[start:start + batch]
        counts = rng.multinomial(n, probabilities, size=len(slab))
        for index, (name, terms) in enumerate(tests):
            sums = np.einsum("ik,kj->ij", counts, terms)
            slab[:, index] = rejects(name, sums, tail)
    return {
        "main": frequency(indicators[:, 0]),
        "excluded": frequency(indicators[:, 1]),
        "exclusion_and_guard": frequency(indicators[:, 1] & indicators[:, 2]) if guard else None,
        "guard": frequency(indicators[:, 2]) if guard else None,
        "joint": frequency(indicators[:, 0] & indicators[:, -1]) if guard else frequency(indicators[:, 0]),
    }


def _time_simulator(series: Series, n: int, tail: float):
    """Планировочная аппроксимация: t-квантили check при размере будущей панели."""
    if n < V_MIN:
        return None
    a, b = series.pairs.T
    logs = np.log(b) - np.log(a)
    centered = logs - logs.mean()
    t = t_resamples(centered, BOOT_START, n, POWER_SEED + 1)
    critical = np.quantile(t, [tail, 1 - tail], method="inverted_cdf")
    if not np.all(np.isfinite(critical)):
        return None
    moments = np.column_stack((centered, centered**2))
    mu, square = resampled_means(moments, TRIALS, n, POWER_SEED + n).T
    se = np.sqrt(np.maximum(0, square - mu**2) / (n - 1))

    def test(target: float, protection: float):
        shift = -math.log1p(-target) + math.log1p(-GOALS["V"])
        passes = frequency((mu + shift >= se * critical[1]) & (se > 0))
        return {"joint": passes, "main": passes, "guard": None,
                "excluded": frequency((mu + shift < se * critical[0]) & (se > 0))}

    return test


def _sizes():
    yield from (16, 24, 32, 48, 64, 96, 128, 192, 256, 297, 320, 384)
    n = 512
    while True:
        yield n
        n = math.ceil(n * 1.5)


def _effect_grid(goal: float, alt: float, ceiling: float):
    # Минимум сетки, не непрерывный MDE.
    grid = {0.0, goal, alt, ceiling}
    grid.update(k / 100 for k in range(round(100 * goal) + 1, 41))
    grid.update(k / 100 for k in range(45, 101, 5))
    return sorted(value for value in grid if value <= ceiling + 1e-12)


def plan(panel: Panel, available: int | None = None) -> dict:
    if available is not None and (type(available) is not int or available < 0):
        raise ValueError("available must be a nonnegative independent cluster count")
    metric = panel.primary.metric
    minimum = CHECK_MIN[metric]
    tail = 0.025 if panel.descriptive else TAIL
    result = {
        **panel.identity, "check_sha256": panel.source_sha256, "check_clusters": panel.n,
        "check_minimum": minimum, "check_below_minimum": panel.n < minimum,
        "available": available, "planned_n": None, "tail": tail,
        "seed": POWER_SEED, "trials": TRIALS, "target_power": 0.80,
        "nominal_alternative": ALTERNATIVE[metric], "goal": GOALS[metric],
        "check_summary": {s.metric: [s.summary("a"), s.summary("b")] for s in panel.metrics},
    }
    if any(s.unavailable for s in panel.metrics):
        return {**result, "status": "not_dispatched"}
    if available == 0:
        return {**result, "status": "no_final_clusters", "planned_n": 0}
    time = metric == "V"
    if time:
        a, b = panel.primary.pairs.T
        if not np.isfinite(a).all() or not np.isfinite(b).all():
            return {**result, "status": "incomplete_check_flow"}
        if np.ptp(np.log(b) - np.log(a)) == 0:
            return {**result, "status": "degenerate_time_check"}
        feasible = [-math.inf, 0.99]
    else:
        main = Scenario.from_check(panel.primary)
        feasible = main.limits()
    guard = Scenario.from_check(panel.guard) if panel.guard else None
    guard_limits = guard.limits() if guard else [0.0, 0.0]
    protection = float(np.clip(0, *guard_limits))
    goal = GOALS[metric]
    alt = min(ALTERNATIVE[metric], feasible[1])
    # При потолке, исключающем планируемую пользу, проверяем разрешающую способность
    # для нулевого эффекта. Это не подмена порога преимущества.
    exclude = alt <= goal + 0.001 or protection <= -0.019
    target = float(np.clip(0, *feasible)) if exclude else alt
    criterion = "excluded" if exclude else "joint"
    if exclude and guard and protection > -0.019:
        criterion = "exclusion_and_guard"
    result.update({
        "check_effect": effect(metric, panel.primary.pairs),
        "check_guard_effect": effect(guard.metric, guard.observed) if guard else None,
        "planning_criterion": criterion, "alternative": target,
        "guard_alternative": protection if guard else None,
        "feasible_ceiling_given_check": None if time else feasible[1],
        "simulation": "shift_check_log_t" if time else "empirical_cluster_mixture",
    })
    if exclude and target >= goal - 0.001:
        return {**result, "status": "no_feasible_reference_effect"}
    search = []
    for n in ([available] if available is not None else _sizes()):
        if time:
            test = _time_simulator(panel.primary, n, tail)
        else:
            def test(target, safety):
                return simulate(main, guard, n, target, safety, tail)
        trial = test(target, protection) if test else None
        score = trial[criterion] if trial else None
        search.append({"n": n, "criterion_power": score})
        if available is not None or (score and score["wilson95"][0] >= 0.8):
            break
    result.update({"planned_n": n, "search": search, "at_alternative": trial})
    if not trial:
        return {**result, "status": "insufficient_independent_clusters"}
    grid = []
    for delta in _effect_grid(goal, alt, feasible[1]):
        comparison = test(delta, protection)
        grid.append({"effect": delta, "joint": comparison["joint"] if comparison else None})
    powered = [r["effect"] for r in grid if r["effect"] > goal
               and r["joint"] and r["joint"]["wilson95"][0] >= 0.80]
    return {
        **result, "status": "pilot_short" if panel.n < minimum else "simulated",
        "joint_power_lower_at_least_80": not exclude and trial["joint"]["wilson95"][0] >= 0.8,
        "grid": grid, "mde_at_80_on_grid": min(powered, default=None),
        "at_primary_boundary": test(goal, protection),
        "at_guard_boundary": test(alt, -0.02) if guard else None,
        "at_check_distribution": test(result["check_effect"], result["check_guard_effect"]),
    }
