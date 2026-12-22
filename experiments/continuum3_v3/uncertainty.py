"""Парные единицы — только целые блоки и проекты, никогда повторные чтения."""
import math
from random import Random
from statistics import mean

from .codec import require

REPLICATES = 10000
BOOTSTRAP = 31020261222


def pair(new, base, *, savings=False):
    """Процентильный bootstrap, при цене отношение средних, не среднее отношений."""
    require(len(new) == len(base) > 0, "missing matched units")
    n = len(new)
    differences = [a-b for a, b in zip(new, base)]
    if savings:
        require(min(base) > 0, "undefined paired savings")
    result = dict(n=n, total=sum(new), baseline=sum(base), mean=mean(new), baseline_mean=mean(base),
                  wins=sum((v < 0 if savings else v > 0) for v in differences),
                  losses=sum((v > 0 if savings else v < 0) for v in differences),
                  ties=differences.count(0), paired=differences, metric="saving" if savings else "difference")

    def estimate(indices):
        if savings:
            return 1 - sum(new[i] for i in indices) / sum(base[i] for i in indices)
        return sum(differences[i] for i in indices) / n

    result["estimate"] = point = estimate(range(n))
    if (savings and len({a/b for a, b in zip(new, base)}) == 1) or (not savings and len(set(differences)) == 1):
        interval = [point, point]
    else:
        rng = Random(BOOTSTRAP)
        dist = sorted(estimate(rng.choices(range(n), k=n)) for _ in range(REPLICATES))
        interval = [dist[249], dist[9749]]
    result["ci95"] = interval
    result["degenerate"] = interval[0] == interval[1]
    return result


def zero_upper(n):
    return 1 - 0.05 ** (1/n) if n else None


def future():
    """Точный двусторонний знаковый тест, с усреднением по числу расхождений."""
    def probability(n, k, p):
        return math.comb(n, k) * p**k * (1-p)**(n-k)

    def power(n):
        answer = 0.0
        for discord in range(1, n+1):
            tail, conditional = 0.0, 0.0
            for k in range(discord//2+1):
                tail += probability(discord, k, 0.5)
                if tail > .025:
                    break
                conditional += probability(discord, k, 2/3) + probability(discord, discord-k, 2/3)
            answer += probability(n, discord, .30) * conditional
        return answer

    return dict(n_zero_for_one_percent=math.ceil(math.log(.05)/math.log(.99)),
                assumptions={"win": .20, "loss": .10, "alpha": .05, "null": 0.0},
                n=300, power_against_zero=power(300),
                approx_n_for_margin_5pp=math.ceil(1.96**2 * (.30-.10**2) / .05**2))
