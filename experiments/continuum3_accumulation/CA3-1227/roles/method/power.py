"""Планирование до наблюдения результатов. Python 3.12+, только стандартная библиотека."""
from bisect import bisect
from collections import Counter, defaultdict
from itertools import accumulate, product
from math import atan, ceil, cos, isclose, pi, sin, sqrt
from pathlib import Path
from random import Random
from statistics import NormalDist
import argparse
import hashlib
import json

ROOT = Path(__file__).resolve().parent
SCENARIOS = (ROOT / "scenarios.json").read_bytes()
CFG = json.loads(SCENARIOS)


def t_critical(df, alpha):
    # Для t > 0: F(t) = 1/2 + I(atan(t/sqrt(df))) / (2 I(pi/2)).
    # I(x) — интеграл cos(u)^(df-1) от 0 до x.
    def integral(x):
        c, s = cos(x), sin(x)
        val = s if df % 2 == 0 else x
        for m in range(2 + (df + 1) % 2, df, 2):
            val = (s * c ** (m - 1) + (m - 1) * val) / m
        return val
    target = (1 - 2 * alpha) * integral(pi / 2)
    lo, hi = 0, 100
    for _ in range(55):
        mid = (lo + hi) / 2
        if integral(atan(mid / sqrt(df))) < target:
            lo = mid
        else:
            hi = mid
    return hi


def above(s, ss, n, critical, margin=0):
    # Односторонняя граница среднего; нулевая дисперсия не доказывает превосходство.
    var = n * ss - s * s
    return var > 1e-10 and s - n * margin > critical * sqrt(var / (n - 1))


def stable(values):
    return sum(x > 0 for x in values) * 2 > len(values) and sum(values) > max(values) + 1e-12


def cumulative(pmf):
    items = list(pmf)
    cdf = list(accumulate(pmf.values()))
    assert isclose(cdf[-1], 1, abs_tol=1e-11) and min(pmf.values()) >= 0
    cdf[-1] = 1
    return lambda r: items[bisect(cdf, r)]


def conditional(contrast, discord, d_rate):
    win, loss = (discord + contrast) / 2, (discord - contrast) / 2
    assert 0 <= win <= d_rate and 0 <= loss <= 1 - d_rate
    return win / d_rate, loss / (1 - d_rate)


def joint(d, h, m, rh, rm):
    # Одна сдача D на пробу. Условно на D независимы ошибки D10 и D0.
    ph, pm = conditional(h, rh, d), conditional(m, rm, d)
    pmf = defaultdict(float)
    for idx, (val, weight) in enumerate(((1, d), (-1, 1 - d))):
        for i, j in product((0, 1), repeat=2):
            pmf[i * val, j * val] += (weight * (ph[idx] if i else 1 - ph[idx])
                                      * (pm[idx] if j else 1 - pm[idx]))
    return pmf


def convolve(pmf, step):
    out = defaultdict(float)
    for (a, b), p in pmf.items():
        for (c, d), q in step.items():
            out[a + c, b + d] += p * q
    return out


def family_sampler(case, slots):
    noise = CFG["noise"][case["noise"]]
    r, rm = noise["discordance"], noise["m_discordance"]
    offsets = [0] * 4 if case.get("flat") else noise["offsets"]
    assert slots % 4 == 0 and isclose(sum(offsets), 0, abs_tol=1e-12)
    at_ten = {(0, 0): 1.0}
    for _ in range(slots):
        at_ten = convolve(at_ten, {(-1, 0): r / 2, (0, 0): 1 - r, (1, 0): r / 2})
    h10 = cumulative({a: p for (a, _), p in at_ten.items()})
    late, early = [], []
    for u, v in product((-1, 1), repeat=2):
        shift = u * noise["family"] + v * noise["wave"]
        last = first = {(0, 0): 1.0}
        for offset in offsets * (slots // 4):
            h, m = case["h200"] + shift + offset, case["m200"] + shift + offset
            last = convolve(last, joint(noise["d_rate"], h, m, r, rm))
            a = case["h50"] + shift + offset
            conditional(a, r, noise["d_rate"])
            first = convolve(first, {(-1, 0): (r - a) / 2, (0, 0): 1 - r, (1, 0): (r + a) / 2})
        for i, key in enumerate(("h200", "m200")):
            assert isclose(sum(pair[i] * p for pair, p in last.items()) / slots,
                           case[key] + shift, abs_tol=1e-10)
        late.append(cumulative(last))
        early.append(cumulative({a: p for (a, _), p in first.items()}))
    # Один знак u на семью и независимые v для 50, 200.
    def sample(rand):
        u = 2 * int(rand() < .5)
        h, m = late[u + (rand() < .5)](rand())
        g = h - early[u + (rand() < .5)](rand())
        return h, m, g

    var_u, var_v = noise["family"] ** 2, noise["wave"] ** 2
    def variance(mean, discord):
        within = discord - mean ** 2 - var_u - var_v - sum(x*x for x in offsets) / 4
        return var_u + var_v + within / slots
    vh, vm = variance(case["h200"], r), variance(case["m200"], rm)
    vg = vh + variance(case["h50"], r) - 2 * var_u
    sds = {"H": sqrt(vh), "G": sqrt(vg), "M": sqrt(vm), "H10": sqrt(r / slots)}
    return sample, h10, sds


def rates(counter, n):
    return {name: round(total / n, 6) for name, total in counter.items()}


def probe_pilot(sample, h10, rand, reps):
    counts = Counter()
    for _ in range(reps):
        h, m, g = zip(*(sample(rand) for _ in range(5)))
        placebo = [h10(rand()) for _ in range(5)]
        p = sum(placebo)
        threshold = max(abs(p), sqrt((5 * sum(x*x for x in placebo) - p*p) / 4), 1)
        old = stable(h) and sum(m) > 0
        growth = old and stable(g)
        counts["H_positive"] += sum(h) > 0
        counts["G_positive"] += sum(g) > 0
        counts["history_sign_gate"] += old
        counts["growth_sign_gate"] += growth
        counts["history_above_noise"] += old and sum(h) > threshold
        counts["growth_above_noise"] += growth and sum(h) > threshold and sum(g) > sqrt(2)*threshold
        counts["H10_abs_at_least_10pp"] += abs(p) >= 4  # 5 × 8 пар
    return rates(counts, reps)


def probe_power(case, slots, random, reps):
    sample, h10, sd = family_sampler(case, slots)
    result = {"slots": slots, "family_sd_pp": {k: round(v*100, 4) for k, v in sd.items()}}
    if slots == 8:
        result["pilot5"] = probe_pilot(sample, h10, random, CFG["pilot_draws"])
    if slots not in case.get("grid_slots", []):
        return result
    grid = CFG["probe_grid"]
    critical = {n: t_critical(n-1, .025) for n in grid}
    counts = {n: Counter() for n in grid}
    # Общие префиксы семей для разных N; разные прогоны независимы.
    for _ in range(reps):
        sh = sm = sg = hh = mm = gg = last = 0
        for n in grid:
            for _ in range(n - last):
                h, m, g = sample(random)
                sh += h
                sm += m
                sg += g
                hh += h*h
                mm += m*m
                gg += g*g
            last = n
            a = above(sh, hh, n, critical[n])
            b = above(sm, mm, n, critical[n])
            c = above(sg, gg, n, critical[n])
            counts[n]["H"] += a
            counts[n]["M_marginal"] += b
            counts[n]["G_marginal"] += c
            counts[n]["H_then_M_then_G"] += a and b and c
    result["power"] = {str(n): rates(counts[n], reps) for n in grid}
    result["first_grid_at_target"] = first_at_target(result["power"])
    return result


def first_at_target(power):
    return {key: next((int(n) for n in power if power[n][key] >= CFG["nominal_target"]), None)
            for key in next(iter(power.values()))}


def null_planning():
    # Только ориентир для отдельной проверки эквивалентности, не правило остановки.
    r = CFG["noise"]["base"]["discordance"]
    pmf = {(0, 0): 1.0}
    for _ in range(40):
        pmf = convolve(pmf, {(-1, 0): r/2, (0, 0): 1-r, (1, 0): r/2})
    _, _, sd = family_sampler(CFG["probes"]["equal"], 8)
    z_limit = NormalDist().inv_cdf(1 - .05 / 6)  # одновременно H, Q, E
    z_inside = NormalDist().inv_cdf((1 + CFG["nominal_target"]) / 2)
    return {
        "p_H10_abs_ge_10pp_under_base_exact": round(sum(p for (x, _), p in pmf.items() if abs(x) >= 4), 8),
        "min_two_sided_sign_p_5_nonzero": 2 / 2**5,
        "H_equivalence_5pp_zero_mean_normal_approx_families": ceil(((z_limit + z_inside) * sd["H"] / .05)**2),
        "P_any_missing_2000_assignments_rate_0005": round(1 - (1-.0005)**2000, 8)
    }


def main_sample(case, noise, rng):
    # 20 независимых блоков по 10 задач. Внутри блока сдвиг общий.
    def shift(key):
        return noise[key] if rng.random() < .5 else -noise[key]
    q = case["q"] + shift("family")
    d = noise["d_rate"] + shift("d_shift")
    up = 10 * rng.binomialvariate(20, .5)
    sd = sb = 0
    for size, sign in ((up, 1), (200 - up, -1)):
        win, loss = conditional(q + sign * noise["block"], noise["discordance"], d)
        passed = rng.binomialvariate(size, d)
        sd += passed
        sb += passed - rng.binomialvariate(passed, win) + rng.binomialvariate(size - passed, loss)
    ratio = case["cost_ratio"] * (1 + shift("cost_spread"))
    known = rng.random() <= (1 - case.get("cost_missing_per_assignment", 0)) ** 400
    return (sd - sb) / 200, (1 - ratio * sb / sd if known and sd and sb else None)


def main_power(case, rng):
    grid = CFG["main_grid"] if case.get("grid") else [5]
    reps = CFG["grid_draws"] if len(grid) > 1 else CFG["pilot_draws"]
    critical = {n: t_critical(n-1, .0125) for n in grid}
    counts = {n: Counter() for n in grid}
    pilot = Counter()
    for _ in range(reps):
        qs, es = [], []
        for n in grid:
            for _ in range(n - len(qs)):
                q, e = main_sample(case, CFG["main_noise"], rng)
                qs.append(q)
                if e is not None:
                    es.append(e)
            known = len(es) == n
            sq, se = sum(qs), sum(es)
            qq, ee = sum(q*q for q in qs), sum(e*e for e in es)
            if n == 5:
                pilot["undefined_E"] += not known
                pilot["Q_at_least_10pp"] += sq >= .1*n - 1e-12
                for cap in (0, 5, 10):
                    pilot[f"quality_{cap}"] += (known and sq >= .1*n - 1e-12
                                                and se >= -cap*n/100 - 1e-12 and stable(qs))
                pilot["savings"] += known and se >= .15*n and sq >= -1e-12 and stable(es)
            k = critical[n]
            counts[n]["Q_gt_10pp"] += above(sq, qq, n, k, .1)
            counts[n]["E_gt_15pct"] += known and above(se, ee, n, k, .15)
            counts[n]["quality_pair"] += known and above(sq, qq, n, k, .1) and above(se, ee, n, k, -.05)
            counts[n]["saving_pair"] += known and above(se, ee, n, k, .15) and above(sq, qq, n, k, 0)
    power = {str(n): rates(counts[n], reps) for n in grid}
    return {"draws": reps, "pilot5": rates(pilot, reps), "power": power,
            "first_grid_at_target": first_at_target(power) if len(grid) > 1 else None}


def calculate():
    assert isclose(t_critical(4, .025), 2.776445105, abs_tol=1e-8)
    assert isclose(t_critical(9, .025), 2.26215716, abs_tol=1e-8)
    assert not stable([4, 1, 1, -1, -1]) and stable([2, 1, 1, -1, 0])
    assert not above(5, 5, 5, 2.77)
    probes, main = {}, {}
    for name, case in CFG["probes"].items():
        probes[name] = []
        for slots in case.get("grid_slots", [8]):
            rng = Random(f"{CFG['seed']}:probes:{name}:{slots}")
            probes[name].append(probe_power(case, slots, rng.random, CFG["grid_draws"]))
    for name, case in CFG["main"].items():
        main[name] = main_power(case, Random(f"{CFG['seed']}:main:{name}"))
    return {"scope": CFG["scope"], "scenarios_sha256": hashlib.sha256(SCENARIOS).hexdigest(),
            "seed": CFG["seed"], "grid_draws": CFG["grid_draws"], "pilot_draws": CFG["pilot_draws"],
            "null_planning": null_planning(), "probes": probes, "main": main}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Сверить точные байты, не записывать")
    args = parser.parse_args()
    result = (json.dumps(calculate(), ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    out = ROOT / "power.json"
    if args.check:
        if result != out.read_bytes():
            raise SystemExit("FAIL: power.json differs")
        print("PASS: exact replay")
    else:
        out.write_bytes(result)
    print(out.name, hashlib.sha256(result).hexdigest())
