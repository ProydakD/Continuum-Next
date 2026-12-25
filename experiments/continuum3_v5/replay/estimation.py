"""Независимые парные интервалы по замороженной спецификации."""

from fractions import Fraction
from math import expm1, log, sqrt
from statistics import fmean

import numpy as np

from .io import require

SEEDS = (5272501, 5272502)
THRESHOLDS = {"I": .03, "V": .15}


def support(metric, a, b, tail):
    """Инверсия смеси. Используются не округлённые проценты, а парные уровни."""
    ratio = metric == "I"
    low, high = (-2., 2 / 3) if ratio else (-1., 1.)
    stakes = np.array([.999] + [2. ** -j for j in range(1, 17)])
    first = .999 if metric.endswith("_guard") else .5
    logw = np.log([first] + [(1 - first) / 16] * 16)
    levels, counts = np.unique(np.column_stack([a, b]), axis=0, return_counts=True)
    x, y = levels.T
    result = []
    for sign in [1, -1]:
        left, right = low, high
        for _ in range(48):
            t = (left + right) / 2
            if ratio:
                z = sign * ((1 - t) * y - x) / (2 + t if sign > 0 else 2 - 3 * t)
            else:
                z = sign * (x - y - t) / (1 + sign * t)
            log_terms = np.log1p(np.outer(stakes, z)) @ counts
            reject = np.logaddexp.reduce(log_terms + logw) >= -log(tail)
            if reject == (sign == 1):
                left = t
            else:
                right = t
        result.append(left if sign > 0 else right)
    return result


def resample(metric, a, b, tail, seed, size):
    n = len(a)
    if metric == "V":
        values = np.log(b) - np.log(a)
    elif metric == "I":
        values = np.column_stack((a, b))
    else:
        values = a - b
    u, counts = np.unique(values, return_counts=True, axis=0)
    rng = np.random.Generator(np.random.PCG64(seed))
    samples = np.empty(size)
    for start in range(0, size, 2048):
        out = samples[start:start + 2048]
        freq = rng.multinomial(n, counts / n, size=len(out))
        if metric == "I":
            x, y = (freq @ u).T
            out[:] = 1 - x / y
        elif metric == "V":
            mean = (freq @ u) / n
            delta = mean - np.mean(values)
            sq = (freq @ (u ** 2)) - n * mean ** 2
            se = np.sqrt(np.maximum(sq, 0) / (n * (n - 1)))
            with np.errstate(divide="ignore", invalid="ignore"):
                out[:] = np.where(delta == 0, 0, delta / se)
        else:
            out[:] = (freq @ u) / n
    qs = np.quantile(samples, [tail, 1 - tail], method="inverted_cdf")
    if metric == "V":
        scale = np.std(values, ddof=1) / sqrt(n)
        qs = -np.expm1(qs[::-1] * scale - np.mean(values))
    return qs.tolist()


def bootstrap(metric, a, b, tail):
    target = .15
    for draws in (50000, 100000, 200000, 400000):
        intervals = [resample(metric, a, b, tail, seed, draws) for seed in SEEDS]
        bounds = [min(i[0] for i in intervals), max(i[1] for i in intervals)]
        stable = max(abs(x - y) for x, y in zip(*intervals)) <= max(.001, .05 * (bounds[1] - bounds[0]))
        if metric == "V":
            stable &= len({(lo >= target, hi < target) for lo, hi in intervals}) == 1
        if stable:
            break
    if bounds[0] == bounds[1]:
        stable = False
    return dict(seeds=SEEDS, draws=draws, intervals=intervals,
                envelope=bounds if stable else None, stable=stable)


def estimate(metric, a, b):
    if metric == "I":
        return 1 - fmean(a) / fmean(b)
    if metric == "V":
        return -expm1(fmean(log(x) - log(y) for x, y in zip(a, b)))
    return fmean(a - b)


def infer(metric, panel, exploratory=False):
    """Строка — проект или блок. Никогда не создавать строку из пустого финала."""
    require(panel, metric, "empty")
    ordered = [panel[k] for k in sorted(panel)]
    a, b = [np.array([r[k] for r in ordered], dtype=float) for k in "ab"]
    tail = .025 if exploratory else .0025
    point = estimate(metric, a, b)
    boot = bootstrap(metric, a, b, tail)
    if metric == "V":
        ci = boot["envelope"] if boot["stable"] and len(panel) >= 64 else None
    else:
        ci = support(metric, a, b, tail)
    n = sum(r["n"] for r in ordered)
    ans = dict(units=len(panel), n=n, weight=1 / len(panel), effect=point, interval=ci,
               threshold=-.02 if metric.endswith("_guard") else THRESHOLDS.get(metric, .05),
               tail=tail, bootstrap=boot, a=fmean(a), b=fmean(b))
    high = []
    for arm in "ab":
        total = sum(r[arm + "_sum"] for r in ordered)
        done = sum(r.get(arm + "_done", r["n"]) for r in ordered)
        high.append(np.array([r.get(arm + "_hi", r[arm]) for r in ordered]))
        ans[arm + "_sum"] = total
        ans[arm + "_done"] = done
        ans[arm + "_completion"] = fmean(r.get(arm + "_completion", 1) for r in ordered)
        ans[arm + "_conditional"] = total / done if done and metric not in ("I", "V") else None
    ans["sensitivity"] = [estimate(metric, a, high[1]), estimate(metric, high[0], b)]
    return ans


def contrast(units, candidate, baseline):
    """Вход: {проект: {ветвь: [(успехи, n, завершено, достижимый максимум), ...]}}."""
    pairs = {}
    for unit, arms in units.items():
        row = dict(candidate=candidate, baseline=baseline)
        left = [x[1] for x in arms[candidate]]
        require(left == [x[1] for x in arms[baseline]] and all(left), unit, "denominators")
        row["n"] = sum(left)
        for tag, branch in zip("ab", [candidate, baseline]):
            cells = arms[branch]
            row[tag] = float(sum(Fraction(x[0], x[1]) for x in cells) / len(cells))
            row[tag + "_sum"] = sum(cell[0] for cell in cells)
            if len(cells[0]) > 2:
                row[tag + "_done"] = sum(cell[2] for cell in cells)
                row[tag + "_completion"] = float(sum(Fraction(x[2], x[1]) for x in cells) / len(cells))
                row[tag + "_hi"] = float(sum(Fraction(x[3], x[1]) for x in cells) / len(cells))
        pairs[unit] = row
    return pairs
