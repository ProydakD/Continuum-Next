"""Ветвление по неопределённости выбора, а не пригодности отдельных голосов."""
from collections import Counter
from itertools import product, permutations
from functools import lru_cache
import sys
import json

sys.path.insert(0, "tests")
from test_273_pairs import pairwise, Sample


def compile_tree(table):
    @lru_cache(None)
    def solve(worlds, pending):
        answers = {table[world] for world in worlds}
        if len(answers) == 1:
            return 0, 0, answers.pop()
        options = []
        for i in pending:
            branches = [solve(tuple(w for w in worlds if w[i] == outcome),
                              tuple(j for j in pending if j != i)) for outcome in "ab"]
            total = len(worlds) + sum(b[0] for b in branches)
            worst = 1 + max(b[1] for b in branches)
            options.append((total, worst, (i, branches[0][2], branches[1][2])))
        return min(options)

    return solve(tuple(table), (0, 1, 2))[2]


def consult(tree, world):
    asked = []
    while not isinstance(tree, str):
        i, left, right = tree
        asked.append(i)
        tree = left if world[i] == "a" else right
    return tree, len(asked)


def fixed(table, world, order):
    candidates = list(table)
    for count, i in enumerate(order):
        if len({table[w] for w in candidates}) == 1:
            return count
        candidates = [w for w in candidates if w[i] == world[i]]
    return len(order)


options = list(product(("main", "other", None), ("scan", "other scan"), ("ab", "abc")))
cost = Counter()
for second, third in product(options, repeat=2):
    names = (("main", "scan", "ab"), second, third)
    cases = {outcomes: [Sample(str(i), *profile, outcome)
                        for i, (profile, outcome) in enumerate(zip(names, outcomes))]
             for outcomes in product("ab", repeat=3)}
    table = {world: pairwise(peers)[2] for world, peers in cases.items()}
    tree = compile_tree(table)
    fixed_cost = [sum(fixed(table, w, order) for w in table) for order in permutations(range(3))]
    cost["best_fixed_per_profile"] += min(fixed_cost)
    cost["fixed_012"] += fixed_cost[0]
    for world, target in table.items():
        result, calls = consult(tree, world)
        cost["calls"] += calls
        cost["full"] += len(world)
        cost["cases"] += 1
        cost["stopped_early"] += calls < len(world)
        cost["errors"] += result != target
        for hidden in "ab":
            extra = Sample("late", "main", "scan", "ab", hidden)
            changed = pairwise(cases[world] + [extra])[2] != result
            cost["hidden_cases"] += 1
            cost["hidden_errors"] += changed
            cost["hidden_errors_early"] += changed and calls < len(world)
print(json.dumps(cost))
