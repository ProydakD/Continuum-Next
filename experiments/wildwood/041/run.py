"""Взаимные запросы всех пар без передачи описания третьей стороны."""
import json
from collections import Counter
from itertools import combinations, permutations, product
import sys

sys.path.insert(0, "tests")
from test_273_pairs import CONFLICT, Sample, pairwise


def question(row):
    # Два типа почтовых адресов: метод или текст + явность привязки.
    return frozenset(row.hypotheses), row.method, row.signature, row.excluded


def receive(local, mail):
    hypotheses, method, label, excluded = mail
    if frozenset(local.hypotheses) != hypotheses:
        return None
    if local.method and method:
        matched = method == local.method
    else:
        matched = label == local.signature
    return (excluded != local.excluded) if matched else None


def winner(peers, veto):
    balance = sum(1 if row.excluded == "a" else -1
                  for row in peers if row.key not in veto and row.method == "main")
    return "scan.b" if balance > 0 else "scan.a"


stats = Counter()
variants = list(product((None, "main", "other"), ("scan", "other scan"), ("ab", "abc"), "ab"))
edges = tuple(combinations(range(3), 2))
for side, second, third in product("ab", variants, variants):
    peers = [Sample("first", "main", "scan", "ab", side),
             Sample("second", *second), Sample("third", *third)]
    rows, _, target = pairwise(peers)
    disputed = {row.key for row in peers if rows["try." + row.key][1] == CONFLICT}
    for schedule in permutations(edges):
        stats["trials"] += 1
        veto = set()
        links = []
        for step, (i, j) in enumerate(schedule):
            verdict = receive(peers[j], question(peers[i]))
            if verdict is not None:
                pair = {peers[j].key, peers[i].key}
                links.append(pair)
                if verdict:
                    veto.update(pair)
            if step == 1:
                partial = veto.copy()
        infection = veto.copy()
        for pair in links * len(peers):
            if infection & pair:
                infection.update(pair)
        for label, rejected in (("local", set()), ("infection", infection),
                                ("pair", veto), ("missing_one", partial)):
            stats[label + "_set_errors"] += rejected != disputed
            stats[label + "_plan_errors"] += winner(peers, rejected) != target
print(json.dumps(stats))
