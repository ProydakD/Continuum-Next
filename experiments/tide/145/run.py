import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

history = import_module("experiments.tide.142.run").history


def evidence(key):
    return dict(kind="evidence", id=key, claim="x", source="bench:1",
                text="измерение", stance="supports")


batches = [[dict(kind="claim", id="x", text="Тезис", requires=[]), evidence("old")],
           [dict(kind="withdraw", target="old", reason="Повтор")], [evidence("new")]]


def write(db, groups):
    key = db.create_task("Опыт", "Тест", "Замер")["id"]
    for i, entries in enumerate(groups):
        db.claim_task(key, expected_revision=2*i+1)
        db.checkpoint_task(key, "Замер", "Готово", entries=entries, expected_revision=2*i+2)
    return key


def states(db, key):
    return [db.handoff(key, revision=i)["claims"][0]["state"]
            for i in range(3, db.get_task(key)["revision"]+1, 2)]


def trial(root):
    db = Store(root / "before")
    key = write(db, batches)
    rows = history(db, key, root / "events.jsonl")
    groups = [r["payload"]["entries"] for r in rows if r["action"] == "checkpointed"]
    results = dict(source=states(db, key))
    for mode, parts in (("ordered", groups), ("batch", [sum(groups, [])])):
        dest = Store(root / mode)
        results[mode] = states(dest, write(dest, parts))
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
