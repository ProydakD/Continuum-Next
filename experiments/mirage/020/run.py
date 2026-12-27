"""Дефицит после выплаты за первую проверку каждой задачи."""
import json
from itertools import product


def audit(cases):
    control = pooled = introductions = harmed = 0
    for needs in cases:
        paid = [min(n, 1) for n in needs]
        budget = len(needs) - sum(paid)
        control += sum(needs) - sum(paid)
        for i, n in enumerate(needs):
            if n > paid[i] and budget >= 2:
                budget -= 2
                paid[i] += 1
                introductions += 1
        harmed += sum(p < min(n, 1) for p, n in zip(paid, needs))
        pooled += sum(needs) - sum(paid)
    return dict(control=control, pooled=pooled, introductions=introductions, harmed=harmed)


print(json.dumps(dict(independent=audit(product(range(3), repeat=4)),
                      common=audit([(n,) * 4 for n in range(3)]))))
