import json
from importlib import import_module

base = import_module("experiments.tide.051.run")

def cells(row):
    rec = row["record"]
    if row["arm"] == "records":
        return [(d["source"], d["stance"], d["withdrawn"]) for d in rec["records"]]
    return [(d[7], d[4], d[5]) for block in rec["blocks"].values() for d in block]


def train(rows, arm, column):
    profile = {}
    for row in rows:
        if row["arm"] == arm:
            for cell in cells(row):
                profile.setdefault(cell[column], set()).add(cell[0])
    return profile


def learn(rows, column):
    left = train(rows, "records", column)
    right = train(rows, "table", column)
    mapping = {}
    for token, sources in right.items():
        matches = [k for k, v in left.items() if v == sources]
        if len(matches) == 1:
            mapping[token] = matches[0]
    return mapping


def main():
    rows = base.load("views")
    train_rows = [r for r in rows if r["case"] < 5]
    test_rows = [r for r in rows if r["case"] >= 5]
    stance, withdrawn = [learn(train_rows, c) for c in (1, 2)]

    def translated(row):
        if row["arm"] == "records":
            return set(cells(row))
        return {(s, stance.get(a), withdrawn.get(b)) for s, a, b in cells(row)}

    features = {"refs": lambda r: set(base.refs(r)),
                "revision": lambda r: (set(base.refs(r)), r["revision"]),
                "translated": translated}
    result = {k: base.join(test_rows, "records", "table", f) for k, f in features.items()}
    print(json.dumps(dict(result, stance=stance, withdrawn=withdrawn)))


if __name__ == "__main__":
    main()
