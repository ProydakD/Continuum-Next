import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store

fields = ("title", "objective", "next_step")
request = dict(zip(fields, ("Порт", "Сверить", "Замер")), request_key="first")


def card(task):
    return {k: task[k] for k in fields}


def trial(root):
    source = Store(root / "before")
    old = source.create_task(**request)
    source.upgrade_copy(root / "upgrade")
    flat = Store(root / "flat")
    new = flat.create_task(**card(old))
    results = {}
    for name, db, task in (("upgrade", Store(root / "upgrade"), old), ("flat", flat, new)):
        same = card(old) == card(db.get_task(task["id"]))
        before = db.status()["tasks"]
        retry = db.create_task(**request)
        results[name] = dict(same=same, counts_equal=before == source.status()["tasks"],
                             same_identity=retry["id"] == task["id"], open=db.status()["tasks"]["open"])
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
