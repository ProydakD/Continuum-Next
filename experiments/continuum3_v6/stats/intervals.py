"""Двусторонние парные интервалы; семейство не сокращается при отсутствии серий."""
import math
from statistics import fmean

import numpy as np


ARMS = {
    "I": ("TRACE", "BASE_I"),
    "II": ("OPT", "FULL"),
    "III": ("MIGRATE", "BASE_III"),
    "IV": ("FULL", "SQL"),
    "V": ("FULL", "SQL"),
    "VI": ("DECISIONS_RULES", "RULES"),
    "VI_guard": ("DECISIONS_RULES", "ASTRA_RULES"),
}
GOALS = {s: (.05, -.02) for s in ("I", "IV", "V", "VI")}
GOALS.update(II=(.15, -.05), III=(.03, -.01))
TAIL = .05 / (2 * 12)
LOG_CRITICAL = math.log(480)
LAMBDAS = (.999,) + tuple(2.0 ** -k for k in range(1, 17))
REPLICATES = 200_000
SEEDS = (273061, 273062)
RANKS = (math.ceil(REPLICATES * TAIL), math.ceil(REPLICATES * (1 - TAIL)))
TIMER_STRESS = .02


def panel_names(study):
    return study, study + "_guard"


def log_weights(guard):
    first = .999 if guard else .5
    return math.log(first), *([math.log((1 - first) / 16)] * 16)


def log_e(deltas, theta, guard):
    scales = [(d - theta) / (1 + theta) for d in deltas]
    terms = [w + math.fsum(math.log1p(lam * x) for x in scales)
             for lam, w in zip(LAMBDAS, log_weights(guard))]
    peak = max(terms)
    return peak + math.log(math.fsum(math.exp(t - peak) for t in terms))


def lower(deltas, guard=False):
    if not deltas or not all(-1 <= d <= 1 for d in deltas):
        raise ValueError("ожидаются парные разности из [-1,1]")
    lo, hi = -1., 1.
    for _ in range(55):
        mid = (lo + hi) / 2
        if mid in (lo, hi):
            break
        if log_e(deltas, mid, guard) >= LOG_CRITICAL:
            lo = mid
        else:
            hi = mid
    return lo


def rate_interval(deltas, guard):
    return [lower(deltas, guard), -lower([-d for d in deltas], guard)]


def estimate(study, pairs):
    if study == "II":
        return 1 - math.exp(fmean(math.log(a) - math.log(b) for a, b in pairs))
    if study == "III":
        a, b = zip(*pairs)
        return 1 - math.fsum(a) / math.fsum(b)
    return fmean(a - b for a, b in pairs)


def bootstrap(study, panels, seed):
    """Один и тот же индексный вектор для обеих метрик и всех ветвей проекта."""
    rng = np.random.Generator(np.random.PCG64(seed))
    a, b = np.asarray(panels, dtype=np.float64).transpose(2, 0, 1)
    n = a.shape[1]
    if study == "II":
        log_ratio = np.log(a) - np.log(b)
    sample = np.empty((2, REPLICATES))
    # Ограничиваем объём индексов и промежуточных массивов в одном пакете.
    batch = max(1, 262144 // n)
    for offset in range(0, REPLICATES, batch):
        size = min(batch, REPLICATES - offset)
        idx = rng.integers(0, n, size=(size, n), dtype=np.int64)
        if study == "II":
            ratio = np.exp(log_ratio[:, idx].mean(axis=2))
        else:
            ratio = a[:, idx].sum(axis=2) / b[:, idx].sum(axis=2)
        sample[:, offset:offset + size] = 1 - ratio
    ranks = np.array(RANKS) - 1
    return np.partition(sample, ranks, axis=1)[:, ranks].tolist()


def judge(interval, goal):
    if interval[0] >= goal:
        return "passes_lower"
    if interval[1] < goal:
        return "below_upper"
    return "inconclusive"


def stability(study, goal, intervals, loo):
    first, second = intervals
    reasons = []
    if any(hi - lo <= 1e-12 for lo, hi in intervals):
        reasons.append("degenerate")
    if judge(first, goal) != judge(second, goal):
        reasons.append("seed_flip")
    if max(abs(x - y) for x, y in zip(first, second)) > .01:
        reasons.append("seed_shift_gt_1pp")
    if loo is not None and loo[0] < goal <= loo[1]:
        reasons.append("leave_one_out_crosses_goal")
    stress = None
    if study == "II":
        # Неблагоприятная относительная ошибка в противоположных направлениях.
        factor = (1 + TIMER_STRESS) / (1 - TIMER_STRESS)
        stress = [1 - (1 - first[0]) * factor, 1 - (1 - first[1]) / factor]
        if judge(first, goal) != judge(stress, goal):
            reasons.append("timer_sensitive")
    return dict(raw_intervals=intervals, timer_stress=stress, reasons=reasons)
