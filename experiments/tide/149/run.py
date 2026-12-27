import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

history = import_module("experiments.tide.142.run").history


def scenario(root, order):
    db = Store(root / "live")
    keys = {k: db.create_task(k, "Проверка", "Замер")["id"] for k in "AB"}
    snapshots = []

    def observe():
        snapshots.append([db.get_task(k)["revision"] for k in keys.values()])

    observe()
    first = history(db, keys["A"], root / "first.jsonl")
    for k in order:
        db.claim_task(keys[k], expected_revision=1)
        observe()
        db.checkpoint_task(keys[k], "Финиш", "Замер", expected_revision=2)
        observe()
    second = history(db, keys["B"], root / "second.jsonl")
    db.check_history(keys["A"], root / "first.jsonl", revision=len(first))
    full = [history(db, key, root / f"{k}.jsonl") for k, key in keys.items()]
    return [first, second], full, snapshots


def trial(root):
    results = {}
    for order in ["AB", "BA"]:
        parts, full, observed = scenario(root / order, order)
        lower = max(p[-1]["seq"] for p in parts)
        upper = min(rows[len(p)]["seq"] for p, rows in zip(parts, full) if len(rows) > len(p))
        results[order] = dict(start=lower, stop_exclusive=upper, joint=lower < upper,
                              observed=list(map(len, parts)) in observed,
                              unchanged=parts == full)
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
