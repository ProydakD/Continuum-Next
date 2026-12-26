"""Робастная смесь наборов прямых проверок; точный расчёт без генератора случайности."""
from collections import Counter
from itertools import combinations, combinations_with_replacement, permutations, product
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet, plan

keys = "abc"
tickets = 6
history = Counter("рушник лён лён ситец ситец ситец ситец ситец ситец ситец".split())
worlds = list(permutations(history.values()))


def baseline(prices, budget, fault):
    events = []
    designs = [plan(h, cost=p) for h, p in zip(keys, prices)]
    while len(events) < len(keys):
        answer = choose(packet("now", *events, designs=designs), max_cost=budget, direct_confirmation=True)
        if not answer["recommended"]:
            return 0
        key = answer["recommended"][-1]
        price = prices[keys.index(key)]
        assert budget >= price
        budget -= price
        if key == fault:
            return 1
        failed = measurement(key, key, hit=False)
        failed[-1]["cost"] = price
        events.append(failed)
    return 0


def worst(coverage):
    return min(sum(p * n for p, n in zip(w, coverage)) for w in worlds)


def mixtures(prices, budget):
    sets = [set(group) for size in (1, 2, 3) for group in combinations(range(3), size)
            if sum(prices[i] for i in group) <= budget]
    maximal = [s for s in sets if not any(s < t for t in sets)]
    for book in combinations_with_replacement(maximal, tickets):
        yield tuple(sum(i in s for s in book) for i in range(3))


cases = archive_wins = lottery_wins = lottery_losses = differences = 0
totals = Counter()
for prices in product((1, 2, 3), repeat=3):
    for budget in range(max(prices), sum(prices)):
        cases += 1
        books = list(mixtures(prices, budget))
        # Слепой к архиву вариант максимизирует сначала наименьшее покрытие.
        blind = max(books, key=lambda x: sorted(x))
        insured = max(books, key=worst)
        greedy = tuple(tickets * baseline(prices, budget, h) for h in keys)
        for label, choice in (("greedy", greedy), ("insured", insured), ("blind", blind)):
            totals[label] += worst(choice)
        differences += sorted(insured) != sorted(blind)
        archive_wins += worst(insured) > worst(blind)
        lottery_wins += worst(insured) > worst(greedy)
        lottery_losses += worst(insured) < worst(greedy)
print(json.dumps(dict(cases=cases, archive_wins=archive_wins, lottery_wins=lottery_wins,
                      lottery_losses=lottery_losses, different_coverage=differences,
                      worst_total=totals, maximum=cases * tickets * history.total())))
