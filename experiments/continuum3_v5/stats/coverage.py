"""Синтетические проверки покрытия, не результаты предметных исследований."""

from __future__ import annotations

import math

import numpy as np

from .bounds import BOOT_START, TAIL, _bootstrap_ci, effect, log_bets, rejects
from .power import frequency

COVERAGE_SEED = 5272521
OUTER = 500
E_TRIALS = 50_000


def finite_coverage(metric, pairs, probabilities, n, seed, trials=E_TRIALS):
    pairs = np.asarray(pairs, dtype=float)
    prob = np.asarray(probabilities)
    theta = effect(metric, (prob @ pairs)[None, :])
    freq = np.random.Generator(np.random.PCG64(seed)).multinomial(n, prob, size=trials)
    upper, lower = [
        rejects(metric, np.einsum("ik,kj->ij", freq, log_bets(metric, pairs, theta, side)), TAIL)
        for side in (False, True)
    ]
    return {"true_effect": theta, "n": n, "false_lower": frequency(lower),
            "false_upper": frequency(upper), "covered": frequency(~(upper | lower))}


def bootstrap_coverage(metric, pairs, probabilities, n, seed, outer=OUTER):
    # Прямой вызов ядра на 50 000 перетасовок. Одно семя, без расширения:
    # именно первичная проверка алгоритма, не более консервативная огибающая.
    rng = np.random.Generator(np.random.PCG64(seed))
    pairs = np.array(pairs, dtype=float)
    theta = (-math.expm1(float(np.array(probabilities) @ np.log(pairs[:, 0] / pairs[:, 1])))
             if metric == "V" else effect(metric, (np.array(probabilities) @ pairs)[None, :]))
    lower, upper, invalid = [], [], 0
    for _ in range(outer):
        observations = pairs[rng.choice(len(pairs), n, p=probabilities)]
        band = _bootstrap_ci(metric, observations, BOOT_START, int(rng.integers(2**63)), TAIL)
        if band is None:
            invalid += 1
        else:
            lower.append(band[0] > theta)
            upper.append(band[1] < theta)
    result = {"true_effect": theta, "invalid": invalid, "n": n, "outer": outer}
    if lower:
        result.update(false_lower=frequency(lower), false_upper=frequency(upper),
                      covered=frequency(~(np.array(lower) | upper)))
    return result


def coverage():
    seed = COVERAGE_SEED
    rare = ("IV_guard", [(0, 1), (1, 1)], [0.02, 0.98], 297)
    binary = ("VI", [(0, 1), (0, 0), (1, 0)], [0.05, 0.85, 0.10], 128)
    cost = ("I", [(1.164, 3), (2.328, 1.5), (1.746, 1.5)], [0.2, 0.2, 0.6], 384)
    fraction = ("III", [(0.96, 0.85), (0.50, 0.55), (0.90, 0.85)],
                [0.25, 0.15, 0.60], 297)
    times = ("V", [(0.85 * math.exp(x), 1) for x in (-0.3, 0, 0.3)],
             [0.25, 0.50, 0.25], 64)
    skew = ("V", [(0.85 * math.exp(x), 1) for x in (-0.02, 0.38)], [0.95, 0.05], 64)
    return {
        "seed": seed, "tail": TAIL, "draws_per_bootstrap": BOOT_START,
        "bounded": {s[0]: finite_coverage(*s, seed + i)
                    for i, s in enumerate((cost, fraction, binary, rare))},
        "paired_bootstrap": {name: bootstrap_coverage(*s, seed + 100 + i)
                             for i, (name, s) in enumerate((
                                 ("guard_sparse", rare), ("V_symmetric", times), ("V_skew", skew)
                             ))},
    }
