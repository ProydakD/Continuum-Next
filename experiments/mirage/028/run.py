"""Модальность: все ещё возможные статусы совместимы со свидетельством."""
import json
from itertools import combinations


def analyze(domain):
    worlds = [w for k in range(1, len(domain) + 1) for w in combinations(domain, k)]
    tests = {
        "not_known_forbidden": lambda w: not all(x == "deny" for x in w),
        "known_not_forbidden": lambda w: all(x != "deny" for x in w),
        "known_allowed": lambda w: all(x == "allow" for x in w),
    }
    out = {}
    for name, accepts in tests.items():
        selected = [w for w in worlds if accepts(w)]
        out[name] = dict(accepted=len(selected),
                         counterexamples=[w for w in selected if set(w) != {"allow"}])
    return out


print(json.dumps({"closed": analyze(["allow", "deny"]),
                  "open": analyze(["allow", "deny", "pending"])}))
