import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store, demo
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def training():
    cues = set()
    for change in (exit_role("first"), witness("a", "counter", True)):
        with TemporaryDirectory() as root:
            a = Store(Path(root) / "train.db", actor="coach")
            key = a.create_task("test", "review", "go")["id"]
            a.claim_task(key, expected_revision=1)
            for rev, entries in [(2, [claim("a"), witness("a", "first")]), (3, [change])]:
                a.checkpoint_task(key, "read", "now", entries=entries, release=False,
                                  expected_revision=rev)
            if stopped(a, key, "a", 4):
                cues.add(a.changes(task_id=key)["events"][-1]["action"])
    return cues


def stopped(store, key, name, rev):
    rows = store.handoff(key, revision=rev)["claims"]
    return next(row for row in rows if row["id"] == name)["state"] != "supported"


def screen(store, key, name, end, cues=None):
    calls = 0
    revisions = range(4, end + 1)
    if cues is not None:
        events = store.changes(task_id=key)["events"]
        calls += 1
        revisions = [e["revision"] for e in events if e["revision"] > 3 and e["action"] in cues]
    for rev in revisions:
        calls += 1
        if stopped(store, key, name, rev):
            return rev, calls
    return None, calls


def exam(cues):
    result = {}
    for build, name in [(demo.scenario, "sla"), (demo.export_scenario, "match")]:
        with TemporaryDirectory() as root:
            path = Path(root) / "demo.db"
            task = build(path)["task"]
            args = Store(path, actor="reader"), task["id"], name, task["revision"]
            result[name] = dict(linear=screen(*args), policy=screen(*args, cues))
    return result


if __name__ == "__main__":
    cues = training()
    print(json.dumps(dict(cues=sorted(cues), exam=exam(cues))))
