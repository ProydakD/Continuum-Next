"""Перекрывающиеся повторные измерения. Цена — число разных проверок, не число записей."""
from itertools import combinations
import json
from pathlib import Path
import tempfile

from continuum_next import Store

CASES = (("AB",), ("AB",), ("AD",), ("AD",), ("B",), ("D",), ("B", "D"))


def observation(source, key, version):
    return dict(kind="evidence", id=f"{source}.{version}", claim=key, source=source, version=version,
                text="measured", stance="supports", conditions="lab")


def prepare(store):
    keys = []
    for index, case in enumerate(CASES):
        key = store.create_task(f"task {index}", "verify", "review", version="app")["id"]
        keys.append(key)
        store.claim_task(key, expected_revision=1)
        entries = []
        for i, group in enumerate(case):
            entries.append(dict(kind="claim", id=f"p{i}", text="ready"))
            entries.extend(observation(source, f"p{i}", "old") for source in group)
        entries.extend([dict(kind="claim", id="final", text="ready", requires=[f"p{i}" for i in range(len(case))]),
                        observation("report", "final", "fixed")])
        store.finish_task(key, "verified", entries=entries, conclusions=["final"],
                          conditions="lab", expected_revision=2)
    for source in "ABD":
        options = dict(conditions="lab", version="new", reason="replaced")
        preview = store.impact(source, **options)
        store.impact(source, confirm=preview["digest"], **options)
    return keys


def evaluate(store, keys, selected):
    accepted = 0
    for key, case in zip(keys, CASES, strict=True):
        entries = [observation(source, f"p{i}", "new") for i, group in enumerate(case)
                   for source in group if source in selected]
        if entries:
            rev = store.get_task(key)["revision"]
            store.reopen_task(key, "repeat", "record", expected_revision=rev)
            store.claim_task(key, expected_revision=rev + 1)
            store.checkpoint_task(key, "verify", "fresh", entries=entries, release=False, expected_revision=rev + 2)
        card, = store.context(task_id=key, conditions="lab", for_use=True, limit=1)["matches"]
        assert card["task_id"] == key
        final, = [c for c in card["claims"] if c["id"] == "final"]
        if final["action"] == "use":
            assert entries
            store.finish_task(key, "renewed", expected_revision=rev + 3, conclusions=["final"], conditions="lab")
            accepted += 1
    return accepted


def run(root):
    store = Store(root / "panel.db", strict=True)
    keys = prepare(store)
    before = store.audit()
    checks = store.recheck_plan(conditions="lab")["checks"]
    prefix = "".join(sorted(c["source"] for c in checks[:2]))
    results = {}
    for size in range(4):
        for pair in combinations("ABD", size):
            selection = "".join(pair)
            path = store.backup(root / f"copy-{selection}.db")
            hits = evaluate(Store(path, strict=True, create=False), keys, selection)
            oracle = sum(all(set(group).intersection(pair) for group in case) for case in CASES)
            assert hits == oracle
            results[selection] = hits
    bundles = {}
    for budget in range(4):
        plan = store.recheck_plan(conditions="lab", max_checks=budget)
        summary = plan["bundle"]
        selected = "".join(sorted(c["source"] for c in checks if c["id"] in summary["check_ids"]))
        assert len(selected) <= budget
        assert results[selected] == summary["would_clear"] == max(v for k, v in results.items() if len(k) <= budget)
        bundles[budget] = selected
    assert store.audit() == before
    return dict(first_two=prefix, accepted=results, bundles=bundles)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(Path(work)), sort_keys=True))
