import json
from collections import Counter
from hashlib import sha256
from itertools import permutations, combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.demo import export_scenario


def run(order):
    with TemporaryDirectory() as work:
        path = Path(work) / "export.db"
        packet = export_scenario(path)
        key = packet["task"]["id"]
        revision = packet["task"]["revision"]
        store = Store(path, actor="observer")
        store.claim_task(key, expected_revision=revision)
        for index, event in enumerate(order):
            quantity = amounts[event]
            store.verify_source(key, "sample", expected_revision=revision + index + 1,
                                conditions="local", reason=f"{event}:{quantity}",
                                sha256=sha256(f"items\n{quantity}\n".encode()).hexdigest())
        return {row["id"]: row["state"] for row in store.handoff(key)["claims"]}


def respects(order, relations):
    return all(order.index(first) < order.index(second) for first, second in relations)


amounts = {"A": 16, "B": 15, "C": 16}
histories = {order: run(order) for order in permutations(amounts)}
stats = {}
for size in range(4):
    total = Counter()
    for truth, target in histories.items():
        for links in combinations(combinations(truth, 2), size):
            worlds = [states for order, states in histories.items() if respects(order, links)]
            total["hints"] += 1
            unanimous = {key: values.pop() for key in target if
                         len(values := {state[key] for state in worlds}) == 1}
            total["all_or_nothing"] += len(target) if len(unanimous) == len(target) else 0
            total["invariant"] += len(unanimous)
            total["invariant_errors"] += sum(target[key] != value for key, value in unanimous.items())
            total["format_retained"] += "format" in unanimous
            total["first_errors"] += sum(worlds[0][key] != target[key] for key in target)
            total["first_false_support"] += sum(worlds[0][key] == "supported" != target[key] for key in target)
    stats[size] = total
print(json.dumps(dict(histories={"".join(k): v for k, v in histories.items()}, retained_edges=stats)))
