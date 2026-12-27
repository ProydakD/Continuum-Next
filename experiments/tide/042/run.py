from collections import Counter
import json
from importlib import import_module

lab = import_module("experiments.tide.041.run")
sessions = lab.collect()
old = [row for name, rows in sessions.items() if name < "272" for row in rows]
new = [row for name, rows in sessions.items() if name >= "272" for row in rows]

keys = set()


def strip(value):
    if isinstance(value, dict):
        keys.update(value)
        return "{" + ",".join(json.dumps(k) + ":" + strip(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(strip, value)) + "]"
    return ""


support = Counter()
for name, rows in sessions.items():
    if name < "272":
        layouts = [strip(r) for _, r in rows]
        support.update({s[i:i+20] for s in layouts for i in range(len(s)-19)})
garden = ""
for piece in sorted(k for k, count in support.items() if count >= 2):
    if piece not in garden:
        overlap = max(i for i in range(20) if garden.endswith(piece[:i]))
        garden += piece[overlap:]
samples = [lab.canonical(r).encode() for _, r in new]
methods = dict(empty=b"", last=lab.canonical(old[-1][1]).encode(),
               alphabet=json.dumps(sorted(keys), separators=(",", ":")).encode(),
               garden=garden.encode())
print(json.dumps({k: lab.archive(samples, v) | dict(reserve=len(v)) for k, v in methods.items()}))
