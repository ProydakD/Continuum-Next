import json
from pathlib import Path
from runpy import run_path
import tempfile

from continuum_next.store import Store

lesson_kit = run_path(str(Path(__file__).parents[1] / "116/run.py"))
lesson, clone, trace, delta = (lesson_kit[k] for k in ("lesson", "clone", "trace", "delta"))


def replay(rows, shocks):
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "repair.db", actor="tester")
        task = store.create_task("Урок", "Диагностика", "Замер")["id"]
        for i, batch in enumerate([rows, *shocks]):
            store.claim_task(task, expected_revision=1+2*i)
            store.checkpoint_task(task, "Сверить", "Этап", expected_revision=2+2*i, entries=batch)
        return trace(store, task)


def broken():
    seed, drift, shapes = lesson()
    prefixes = ["b", "a"]
    rows = [clone(e, k) for k in prefixes for e in seed["claims"] + seed["evidence"]]
    shocks = [[clone(drift, k)] for k in prefixes]
    truth = replay(rows, shocks)
    next(r for r in rows if r["id"] == "asla").pop("requires")
    return rows, shocks, shapes, truth


def candidates(rows):
    claims = {r["id"]: r.get("requires", []) for r in rows if r["kind"] == "claim"}
    for child in claims:
        for parent in claims:
            if child == parent:
                break
            if parent in claims[child]:
                continue
            yield (child, parent), [
                dict(r, requires=claims[child]+[parent]) if r["id"] == child else r for r in rows]


if __name__ == "__main__":
    rows, shocks, shapes, truth = broken()
    matches = []
    attempts = list(candidates(rows))
    for edge, variant in attempts:
        trial = replay(variant, shocks)
        if all((1, len(delta(trial[i-1], trial[i]))) in shapes for i in (5, 7)):
            matches.append(dict(edge=edge, exact=trial == truth))
    print(json.dumps(dict(trials=len(attempts), first=attempts[0][0], matches=matches)))
