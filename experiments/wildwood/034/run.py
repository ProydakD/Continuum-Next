"""Никакого решения о выборе лучшего плана; только возражение против повтора."""
from collections import Counter
from itertools import product
import json
import sys

sys.path.insert(0, "tests")
from test_270_planning import choose, measurement, packet, plan, policy

names = "abc"
outcomes = {name: Counter() for name in ("silent", "same_id", "witness", "union")}
example = None
for descriptions in ("XXX", "XYX", "XYZ"):
    designs = [plan(key, text=label) for key, label in zip(names, descriptions)]
    for old, key in enumerate(names):
        past = packet("now", measurement(key, "old", status="failed"), designs=designs)
        for mapping in product((None, "M", "N"), repeat=3):
            config = policy()
            config["bindings"] = [b | dict(method=m) for m, b in zip(mapping, config["bindings"]) if m]
            result = choose(past, policy=config)
            truth = {r["id"] for r in result["skipped"] if "already_attempted" in r["reasons"]}

            def same(i, j):
                if mapping[i] and mapping[j]:
                    return mapping[i] == mapping[j]
                return descriptions[i] == descriptions[j]

            for new, proposed in enumerate(designs):
                wanted = proposed["id"] in truth
                witness = same(old, new)
                # Для трёх вершин достаточно одного промежуточного звена.
                union = any(same(old, i) and same(i, new) for i in range(3))
                if union and not wanted and not example:
                    example = dict(names=descriptions, methods=mapping, past=key, proposal=names[new])
                for mode, veto in dict(silent=False, same_id=old == new, witness=witness, union=union).items():
                    outcomes[mode].update(cases=1, interrupts=int(veto), missed=int(wanted and not veto),
                                          false_veto=int(veto and not wanted))
print(json.dumps(dict(metrics=outcomes, counterexample=example)))
