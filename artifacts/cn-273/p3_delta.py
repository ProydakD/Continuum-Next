"""Поштучное сравнение двух НОВЫХ прогонов P3, в дополнение к проверке против архива."""
from collections import Counter
import json
from pathlib import Path
import sys


def semantic(row):
    if isinstance(row, list):
        return list(map(semantic, row))
    if isinstance(row, dict):
        return {k: semantic(v) for k, v in row.items() if not k.endswith(("_hash", "_ns"))}
    return row


def compare(left, right):
    changed = Counter()
    hashes = Counter()
    seen = set()
    for part in ("assignments", "trials", "judge"):
        ids = set()
        with (left / f"{part}.jsonl").open("rb") as a, (right / f"{part}.jsonl").open("rb") as b:
            for one, two in zip(a, b, strict=True):
                x, y = json.loads(one), json.loads(two)
                key = x["id"]
                if key != y["id"] or key in ids:
                    raise ValueError((part, key))
                ids.add(key)
                for k in x.keys() | y.keys():
                    if k.endswith("_hash"):
                        hashes[part + "." + k] += x.get(k) != y.get(k)
                changed[part] += semantic(x) != semantic(y)
                if part == "trials":
                    changed["probes"] += [r["actual"] for r in x["calls"]] != [r["actual"] for r in y["calls"]]
                    changed["decisions"] += any(x[k] != y[k] for k in
                                                 ("action", "proposal", "submitted", "delivery", "reason"))
        if len(ids) != 72000 or (seen and ids != seen):
            raise ValueError(f"{part}: coverage")
        seen = ids
    print(json.dumps(dict(assignments=len(seen), changes=changed, hash_changes=hashes), indent=2))
    return any(changed.values())


if __name__ == "__main__":
    sys.exit(int(compare(*map(Path, sys.argv[1:]))))
