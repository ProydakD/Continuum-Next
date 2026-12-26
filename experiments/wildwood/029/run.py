import json
import subprocess


def example(name):
    return json.loads(subprocess.check_output(["git", "show", "e80a19d:examples/" + name + ".json"]))

from itertools import permutations
from continuum_next.ledger import Ledger


def assemble(rows, sequence):
    ledger = Ledger()
    for i, key in enumerate(sequence, 2):
        try:
            ledger.publish([rows[key]], "editor", i)
        except ValueError:
            return None
    packet = ledger.packet(dict(workspace="lab", id="lesson", revision=i, head="notes"))
    return tuple(sorted((r["id"], r["state"]) for r in packet["claims"]))


def respects(order, rules):
    return all(order.index(a) < order.index(b) for a, b in rules)


def run():
    rows = {r["id"]: r for r in example("initial") + example("challenge")}
    orders = list(permutations(sorted(rows)))
    results = {o: assemble(rows, o) for o in orders}
    links = {(r["claim"], k) for k, r in rows.items() if "claim" in r}
    links.update((a, k) for k, r in rows.items() for a in r.get("requires", []))
    variants = {}
    for case, ordered in [("lexical", orders), ("alternate", orders[::2] + orders[1::2]),
                          ("reverse", orders[::-1])]:
        mid = len(orders) // 2
        train = [o for o in ordered[:mid] if results[o]]
        test = ordered[mid:]
        prior = [(a, b) for a, b in permutations(rows, 2) if all(o.index(a) < o.index(b) for o in train)]
        checks = dict(learned=lambda o: respects(o, prior), direct=lambda o: respects(o, links),
                      literal=lambda o: o == tuple(rows), any_order=lambda o: True)
        variants[case] = dict(train_ok=len(train), test_ok=sum(bool(results[o]) for o in test),
                              constraints=len(prior), errors={k: sum(f(o) != bool(results[o]) for o in test)
                                                             for k, f in checks.items()})
    return dict(possible=len(orders), final_states=sorted(set(filter(None, results.values()))), splits=variants)


print(json.dumps(run()))
