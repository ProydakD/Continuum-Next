import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from itertools import product, combinations
from collections import Counter
from continuum_next.ledger import Ledger
from continuum_next.applicability import evaluate
from test_applicability import proof

envs = ("dev", "stage", "prod")
parents = ("A", "B", "C")


def replay(available, additions=()):
    ledger = Ledger()
    for i, name in enumerate((*parents, "D", "I"), 2):
        env = available.get(name, envs)
        claims = [dict(kind="claim", id=name, text=name, requires=list(parents) if name == "D" else [])]
        ledger.publish(claims + [proof(name + e, name, e) for e in sorted(env)], name, i)
    if additions:
        ledger.publish([proof(name + e, name, e) for name, e in sorted(additions)], "repair", 7)
    view = ledger.packet(dict(workspace="lab", id="new", version="v1", revision=7, head="local"))
    rows = evaluate(view, strict=True)
    return rows["D"]["usable"], rows["I"]["usable"]


def measure():
    choices = [{e for i, e in enumerate(envs) if mask >> i & 1} for mask in range(1, 8)]
    stats = Counter()
    for values in product(choices, repeat=3):
        available = dict(zip(parents, values))
        holes = {frozenset((p, e) for p in parents if e not in available[p]) for e in envs}
        minimal = [h for h in holes if not any(k < h for k in holes)]
        pairs = all(a & b for a, b in combinations(values, 2))
        real, independent = replay(available)
        stats["worlds"] += 1
        stats["pair_errors"] += pairs != real
        stats["intersection_errors"] += bool(set.intersection(*values)) != real
        stats["negative_errors"] += (frozenset() in holes) != real
        stats["independent_losses"] += not independent
        if not real:
            for patch in minimal:
                ok, kept = replay(available, patch)
                stats["patches"] += 1
                stats["patch_errors"] += not ok
                stats["independent_losses"] += not kept
                for cell in sorted(patch):
                    smaller, kept = replay(available, patch - {cell})
                    stats["unnecessary_cells"] += smaller
                    stats["independent_losses"] += not kept
                stats["single_insufficient"] += len(patch) > 1
    return stats


print(json.dumps(measure()))
