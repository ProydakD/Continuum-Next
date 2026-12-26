"""Одна новая калибровка. Запоминается только ущерб от прежней одиночной потери."""
from itertools import combinations
import json

from continuum_next.applicability import evaluate
from continuum_next.ledger import Ledger
from continuum_next.next_step import _claims, _next_check

roots = "ABCD"
old = ["B", "B", "B", "C", "BC", "BC", "BC", "CD"]
changed = ["A", "A", "A", "D", "AD", "AD", "AD", "CD"]


def measure(graph, missing, repair=None):
    ledger = Ledger()

    def proof(key, env):
        return dict(kind="evidence", id="obs." + key + env, source="lab." + key, claim=key,
                    text="reading", stance="supports", conditions=env, version="meter")

    parents = {k: [] for k in roots}
    parents.update({f"case{i}": list(deps) for i, deps in enumerate(graph)})
    entries = []
    for key, deps in parents.items():
        entries.append(dict(kind="claim", id=key, text="valid", requires=deps))
        entries.append(proof(key, "stage" if key in missing else "prod"))
    ledger.publish(entries, "sensor", 2)
    if repair:
        ledger.publish([proof(repair, "prod")], "inspector", 3)
    task = dict(id="now", version="r1", revision=3 if repair else 2, conclusions=[], head="seed")
    packet = ledger.packet(task)
    states = evaluate(packet, strict=True, conditions="prod", version="r1")
    warnings = [item for section, item in _claims(packet, states) if section == "warnings"]
    choice = _next_check(packet, warnings)["claim"] if warnings else None
    return sum(s["usable"] for s in states.values()), choice


def compare(graph, scent):
    total = dict(baseline=0, scent=0, oracle=0)
    regrets = []
    for n in range(1, len(roots)+1):
        for missing in combinations(roots, n):
            before, first = measure(graph, missing)
            gain = {k: measure(graph, missing, k)[0] - before for k in missing}
            best = max(gain.values())
            chosen = max(missing, key=scent.get)
            total["baseline"] += gain[first]
            total["scent"] += gain[chosen]
            total["oracle"] += best
            if gain[chosen] < best:
                regrets.append(dict(lost="".join(missing), picked=chosen, gain=gain))
    return dict(gains=total, suboptimal=len(regrets), first_regret=next(iter(regrets), None))


full = measure(old, ())[0]
scent = {k: full - measure(old, (k,))[0] for k in roots}
print(json.dumps(dict(memory=scent, steady=compare(old, scent), shifted=compare(changed, scent))))
