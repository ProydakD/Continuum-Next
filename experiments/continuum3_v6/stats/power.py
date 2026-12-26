"""Автономные сценарии планирования. Единица генерации — сразу две панели семьи."""
from functools import lru_cache
import math

import numpy as np

from .intervals import (
    GOALS, LAMBDAS, LOG_CRITICAL, RANKS, REPLICATES, SEEDS,
    judge, log_weights, lower, panel_names, stability,
)


TRIALS = 10_000
POWER_SEED = 273063


def frequency(flags):
    p = float(np.mean(flags))
    se = math.sqrt(p * (1 - p) / len(flags))
    # Wilson: даже ноль наблюдений не доказывает невозможность события.
    z = 1.96
    c = z ** 2 / len(flags)
    w = z * math.sqrt(se * se + c / (4 * len(flags)))
    return dict(count=int(np.sum(flags)), p=p, mcse=se,
                wilson95=[max(0., (p + c / 2 - w) / (1 + c)), min(1., (p + c / 2 + w) / (1 + c))])


def summarize(n, truth, passed, misses, complete, raw, **profile):
    return dict(projects=n, truth=truth, **profile, incomplete=frequency(~complete),
                coverage_if_complete=[frequency(~misses[complete, i]) for i in range(2)],
                simultaneous_coverage_if_complete=frequency(~misses[complete].any(axis=1)),
                main=frequency(complete & passed[:, 0]), guard=frequency(complete & passed[:, 1]),
                joint=frequency(complete & passed.all(axis=1)),
                raw_joint_before_sensitivity=frequency(complete & raw.all(axis=1)))


def correlation(values, probs):
    residuals = values - np.sum(probs[:, None] * values, axis=0)
    std = np.sqrt(np.sum(probs[:, None] * residuals ** 2, axis=0))
    if std.min() < 1e-14:
        return None
    return float(np.sum(probs * residuals[:, 0] * residuals[:, 1]) / std.prod())


def rejects(counts, delta, theta, guard):
    # Монотонность E позволяет принять решение в пороге без 55 шагов инверсии.
    if theta == -1:
        return ~np.all((counts == 0) | (delta == -1), axis=1)
    logs = np.log1p(np.outer((delta - theta) / (1 + theta), LAMBDAS))
    evidence = np.einsum("ij,jk->ik", counts, logs) + log_weights(guard)
    return np.logaddexp.reduce(evidence, axis=1) >= LOG_CRITICAL


def rate_power(rng, n, values, probs, missing=0.):
    counts = rng.multinomial(n, probs, size=TRIALS)
    truth = np.clip(np.sum(probs[:, None] * values, axis=0), -1., 1.)
    complete = rng.random(TRIALS) < (1 - missing) ** n
    passed, misses = [], []
    for i, goal in enumerate(GOALS["I"]):
        x = values[:, i]
        passed.append(rejects(counts, x, goal, i))
        misses.append(rejects(counts, x, truth[i], i) | rejects(counts, -x, -truth[i], i))
    passed = np.column_stack(passed)
    return summarize(n, truth.tolist(), passed, np.column_stack(misses), complete, passed,
                     ties=np.sum((values == 0) * probs[:, None], axis=0).tolist(),
                     correlation=correlation(values, probs), missing_per_project=missing)


def rate_population(target, coupling=.6, refusal=0.):
    # Одна четверть веса меняет исход. Фиксируем долю ничьих до общих отказов.
    def marginal(mean, tie):
        return np.array([(1 - tie - 4 * mean) / 2, tie, (1 - tie + 4 * mean) / 2])

    p, q = marginal(target[0], .4), marginal(target[1], .8)
    q = q if coupling >= 0 else q[::-1]
    # Общий квантиль в части проектов, независимые в остальных.
    a, b = p.cumsum()[:, None], q.cumsum()[None, :]
    overlap = np.maximum(0., np.minimum(a, b) - np.maximum(a - p[:, None], b - q))
    joint = (1 - abs(coupling)) * np.outer(p, q) + abs(coupling) * overlap
    if coupling < 0:
        joint = joint[:, ::-1]
    joint *= 1 - refusal
    joint[1, 1] += refusal
    return np.array([(x, y) for x in (-.25, 0., .25) for y in (-.25, 0., .25)]), joint.ravel()


@lru_cache(maxsize=24)
def binary_histogram(n, seed):
    """При k первых проектах типа A считаем число A в каждой из тех же 200k реплик."""
    rng = np.random.Generator(np.random.PCG64(seed))
    hist = np.zeros((n + 1, n + 1), dtype=np.int64)
    batch = max(1, 262144 // n)
    # Бины каждого исходного проекта, затем префиксы одновременно по всем k.
    for offset in range(0, REPLICATES, batch):
        size = min(batch, REPLICATES - offset)
        idx = rng.integers(0, n, (size, n), dtype=np.int64)
        bins = np.bincount((idx + n * np.arange(size)[:, None]).ravel(), minlength=size * n)
        k = bins.reshape(size, n).cumsum(axis=1)
        for i in range(n):
            hist[i + 1] += np.bincount(k[:, i], minlength=n + 1)
    hist[0, 0] = REPLICATES
    return hist


def quantiles(hist, effects):
    intervals = []
    for column in effects.T:
        order = np.argsort(column)
        cdf = hist[:, order].cumsum(axis=1)
        intervals.append([column[order[(cdf >= rank).argmax(axis=1)]] for rank in RANKS])
    return np.array(intervals).transpose(2, 0, 1)


def price_effects(study, states, proportion):
    # states[type, panel, arm]. Для III база различается между типами.
    p = np.asarray(proportion)[..., None]
    a, b = states[:, :, 0], states[:, :, 1]
    if study == "II":
        ratios = np.log(a) - np.log(b)
        return 1 - np.exp(p * ratios[0] + (1 - p) * ratios[1])
    return 1 - (p * a[0] + (1 - p) * a[1]) / (p * b[0] + (1 - p) * b[1])


def price_population(study, target, spread=1., reverse=False, tie=False):
    """Выбираем цены двух типов, сохраняющие заданную популяционную экономию."""
    delta = np.array([.20, .12] if study == "II" else [.06, .02]) * spread
    if reverse:
        delta[1] *= -1
    if study == "II":
        center = np.log1p(-np.array(target))
        if tie:
            delta = -center
        reference = np.array([[1., 1.], [2., 2.]])
        candidate = reference * np.exp([center + delta, center - delta])
    else:
        reference = np.array([[1., 1.], [2., 2.]])
        if tie:
            delta = np.array(target)
        candidate = reference * (1 - np.array(target)) + np.array([delta, -delta])
    return np.stack((candidate, reference), axis=2)


def price_power(rng, study, n, states, probability=.5, missing=0.):
    truth = price_effects(study, states, probability)
    k = np.arange(n + 1)
    effects = price_effects(study, states, k / n)
    intervals = [quantiles(binary_histogram(n, seed), effects) for seed in SEEDS]
    loo = None if n == 1 else price_effects(study, states, k[:n] / (n - 1))
    raw = np.zeros((n + 1, 2), dtype=bool)
    stable = np.zeros_like(raw)
    for j in k:
        for i, goal in enumerate(GOALS[study]):
            pair = [seed_result[j, i] for seed_result in intervals]
            leave = None if j in (0, n) else sorted(loo[j - 1:j + 1, i])
            raw[j, i] = judge(pair[0], goal) == "passes_lower"
            stable[j, i] = n >= 20 and not stability(study, goal, pair, leave)["reasons"]
    lo, hi = intervals[0].transpose(2, 0, 1)
    misses = (truth < lo) | (truth > hi)
    sample = rng.binomial(n, probability, size=TRIALS)
    complete = rng.random(TRIALS) < (1 - missing) ** n
    probs = np.array([probability, 1 - probability])
    ratios = states[:, :, 0] / states[:, :, 1]
    return summarize(n, truth.tolist(), (raw & stable)[sample], misses[sample], complete, raw[sample],
                     states=states.tolist(), probabilities=probs.tolist(),
                     ties=np.sum(probs[:, None] * (ratios == 1), axis=0).tolist(),
                     missing_per_project=missing, correlation=correlation(1 - ratios, probs))


def feasibility():
    def required(d, guard):
        goal = GOALS["I"][guard]
        if d <= goal:
            return None
        n = 1
        while lower([d] * n, guard) < goal:
            n *= 2
        left = n // 2
        while left + 1 < n:
            mid = (left + n) // 2
            if lower([d] * mid, guard) >= goal:
                n = mid
            else:
                left = mid
        return n

    return [dict(all_wins=required(1, i), all_ties=required(0, i), best_at_six=lower([1] * 6, i))
            for i in range(2)]


def design():
    rng = np.random.Generator(np.random.PCG64(POWER_SEED))
    rates, prices = {}, {}
    for name, n, target, coupling, refusal, missing in (
        ("null", 1024, (0., 0.), .6, 0., 0.),
        ("boundary", 1024, GOALS["I"], .6, 0., 0.),
        ("alternative_6", 6, (.10, 0.), .6, 0., 0.),
        ("alternative_128", 128, (.10, 0.), .6, 0., 0.),
        ("alternative_512", 512, (.10, 0.), .6, 0., 0.),
        ("alternative_1024", 1024, (.10, 0.), .6, 0., 0.),
        ("reversed", 1024, (.10, 0.), -.6, 0., 0.),
        ("failure_stress", 1024, (.10, 0.), .6, .10, .001),
    ):
        values, probs = rate_population(target, coupling, refusal)
        rates[name] = dict(rate_power(rng, n, values, probs, missing), joint_refusal=refusal,
                           coupling=coupling, probabilities=probs.tolist())
    for study, target in (("II", (.25, .02)), ("III", (.06, 0.))):
        prices[study] = {}
        for name, n, truth, spread, missing in (
            ("null", 128, (0., 0.), 1., 0.),
            ("boundary", 128, GOALS[study], 1., 0.),
            ("alternative_3", 3, target, 1., 0.),
            ("alternative_8", 8, target, 1., 0.),
            ("alternative_32", 32, target, 1., 0.),
            ("alternative_128", 128, target, 1., 0.),
            ("reversed", 128, target, 1., 0.),
            ("half_tied", 128, target, 1., 0.),
            ("failure_stress", 128, target, 2., .005),
        ):
            states = price_population(study, truth, spread, name == "reversed", name == "half_tied")
            prices[study][name] = price_power(rng, study, n, states, missing=missing)
    return dict(seed=POWER_SEED, simulations_per_scenario=TRIALS, structural_only=feasibility(),
                hypothetical_rates_I_IV_V_VI=rates, hypothetical_prices=prices)


def from_pilots(roster, seen, studies):
    """Открытая калибровка. Не оценивает обобщение на новые топологии."""
    reports = {}
    for study in sorted(roster):
        if studies[study]["status"] != "pilot_only":
            reports[study] = dict(skipped=studies[study]["status"])
            continue
        # Фиксированный seed на серию: состав запуска не влияет на её результат.
        seed = POWER_SEED + 1 + sorted(GOALS).index(study)
        rng = np.random.Generator(np.random.PCG64(seed))
        names = panel_names(study)
        pairs = np.array([[seen[m, p] for m in names] for p in sorted(roster[study])], dtype=float)
        n = len(pairs)
        if study in ("II", "III"):
            # Двухточечная проекция сохраняет обе оценки, но не полный разброс.
            order = np.argsort(pairs[:, 0, 0] / pairs[:, 0, 1], kind="stable")
            halves = np.array_split(order, 2) if n > 1 else [order, order]
            by_type = np.log(pairs) if study == "II" else pairs
            states = np.array([by_type[group].mean(axis=0) for group in halves])
            if study == "II":
                states = np.exp(states)
            p = len(halves[0]) / n if n > 1 else .5
            result = price_power(rng, study, n, states, p)
            method = "two_strata_projection_not_full_calibration"
        else:
            d = pairs[:, :, 0] - pairs[:, :, 1]
            result = rate_power(rng, n, d, np.full(n, 1 / n))
            method = "empirical_project_distribution"
        reports[study] = dict(result, method=method, seed=seed, provisional_only=True)
    return reports
