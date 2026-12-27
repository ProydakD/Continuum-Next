import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from pathlib import Path
from tempfile import TemporaryDirectory
from examples import planning_session as bench


def snapshots():
    with TemporaryDirectory() as folder:
        root = Path(folder) / "stand"
        uid, _, _ = bench.prepare(root)
        store = bench.journal(root)
        rev = bench.record(store, uid, 3, bench.measure(root, "west"))
        store.finish_task(uid, "Готово", conclusions=["west"], expected_revision=rev, **bench.TARGET)
        before = store.handoff(uid)
        (root / "west").write_bytes(b"0")
        after = store.handoff(uid)
        return before, after


def photo(p):
    rows = [f'{p["task"]["status"]} | {k}: ' +
            ("Не применять" if lab.claims(p)[k].get("watch_blocked") else "нет метки watch_blocked")
            for k in p["task"]["conclusions"]]
    return (p["task"]["head"], p["watch"]["digest"]), rows


if __name__ == "__main__":
    packets = snapshots()
    (h1, w1), (h2, w2) = [photo(p)[0] for p in packets]
    print(json.dumps(dict(same_head=h1 == h2, same_watch=w1 == w2,
                          rows=[photo(p)[1] for p in packets],
                          warnings=["Не применять" in lab.report(p) for p in packets]), ensure_ascii=False))
