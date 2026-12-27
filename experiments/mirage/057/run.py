import copy
import itertools
import json


class Atom(str):
    def __new__(cls, text, origin=None):
        value = super().__new__(cls, text)
        value.origin = origin
        return value


pairs = [("dev", "v2"), ("prod", "v1")]
transforms = {
    "pass": lambda s: s,
    "copy": copy.copy,
    "strip": str.strip,
    "format": lambda s: f"{s}",
    "json": lambda s: json.loads(json.dumps(s)),
}
results = {}
for name, transform in transforms.items():
    counts = dict(lost=0, crossed=0, pair_errors=0)
    for i, j in itertools.product(range(len(pairs)), repeat=2):
        env = transform(Atom(pairs[i][0], i))
        version = transform(Atom(pairs[j][1], j))
        allowed = hasattr(env, "origin") and env.origin == getattr(version, "origin", None)
        counts["lost"] += i == j and not allowed
        counts["crossed"] += i != j and allowed
        counts["pair_errors"] += ((env, version) in pairs) != (i == j)
    results[name] = counts
print(json.dumps(results))
