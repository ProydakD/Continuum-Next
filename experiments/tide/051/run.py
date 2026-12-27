import json
import re
from pathlib import Path


def load(kind, folder="formats-01"):
    path = Path("artifacts", folder, kind + ".jsonl")
    return [json.loads(row) for row in path.read_text("utf8").splitlines()]


def key(row):
    return row["case"], row["phase"]


def refs(row):
    return re.findall(r"S[0-9A-F]{8}", json.dumps(row["record"]))


def join(rows, left, right, feature):
    pending = [row for row in rows if row["arm"] == left]
    hits = errors = total = 0
    for later in rows:
        if later["arm"] != right:
            continue
        total += 1
        matches = [r for r in pending if feature(r) == feature(later)]
        if len(matches) == 1:
            if key(matches[0]) == key(later):
                hits += 1
            else:
                errors += 1
    return dict(total=total, correct=hits, wrong=errors)


if __name__ == "__main__":
    features = {"first": lambda r: refs(r)[0], "all": lambda r: set(refs(r)),
                "head": lambda r: r["head"]}
    print(json.dumps({k: join(load("views"), "records", "table", f)
                      for k, f in features.items()}))
