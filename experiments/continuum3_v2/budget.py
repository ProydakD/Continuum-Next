"""Предварительные потолки. Стандартные ставки на 22.12.2026, без налогов и скидок."""
from math import ceil, comb, log
from statistics import NormalDist

INPUT = 16_384
OUTPUT = 900
SECONDS = 75
MODEL = "gpt-6-luna"
RATES = dict(usd_per_million_input=0.10, cache_write=0.125, output=0.50,
             reference="https://developers.openai.com/api/docs/models/gpt-6-luna")


def estimate(calls):
    inputs, outputs = calls * INPUT, calls * OUTPUT
    cost = (inputs * RATES["usd_per_million_input"] + outputs * RATES["output"]) / 1e6
    conservative = (inputs * RATES["cache_write"] + outputs * RATES["output"]) / 1e6
    return dict(calls=calls, input_tokens=inputs, output_tokens=outputs,
                request_seconds=SECONDS * calls, standard_usd=round(cost, 8),
                all_input_at_cache_write_usd=round(conservative, 8))


def paired_power(n, win=0.20, loss=0.10, alpha=0.05):
    """Точный двусторонний знаковый тест, с усреднением по числу различающихся пар."""
    discord = win + loss
    p = win / discord
    power = 0.
    for m in range(1, n + 1):
        mass = comb(n, m) * discord**m * (1 - discord)**(n - m)
        if mass < 1e-15:
            continue
        cumulative = 0
        for j in range((m + 1) // 2):
            ways = comb(m, j)
            cumulative += ways
            if 2 * cumulative / 2**m > alpha:
                break
            power += mass * ways * (p**j * (1 - p)**(m - j) + p**(m - j) * (1 - p)**j)
    return power


def proposal():
    # Var(C−E) = Pr(разногласие) − (p_выигрыш − p_проигрыш)².
    precision = ceil(NormalDist().inv_cdf(.975)**2 * (.30 - .10**2) / .05**2)
    zero_failures = ceil(log(.05) / log(.99))
    n = 450
    return dict(model=MODEL, effort="none", rates=RATES, max_per_call=estimate(1),
                reader=estimate(12 * 3), other_plans_not_included=dict(
                    second_reader_variant=estimate(12 * 3), extra_reading=estimate(12),
                    neighbor_and_recovery=estimate(12 * 2), writers_two_episodes=estimate(12 * 4),
                    organizations_two_shared_first_episode_plus_two_C=estimate(12 * (2 + 2 * 2 + 2)),
                    private_history_additional_branch=estimate(12 * 3)),
                confirmation=dict(worlds=n, win=.20, loss=.10, power_300=paired_power(300),
                                  power=paired_power(n), symmetric_precision_5pp_normal=precision,
                                  zero_stale_n_for_one_percent=zero_failures,
                                  zero_stale_upper_95=1 - .05**(1 / n), budget=estimate(3 * n)))
