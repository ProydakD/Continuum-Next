import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from pathlib import Path
from tempfile import TemporaryDirectory
from examples import planning_session as bench


def ledger():
    with TemporaryDirectory() as folder:
        root = Path(folder) / "stand"
        uid, prior, _ = bench.prepare(root)
        store = bench.journal(root)
        bench.record(store, prior, 3, bench.calibration(root))
        bench.record(store, uid, 3, bench.measure(root, "south"))
        return [store.handoff(key) for key in [prior, uid]]


def witnesses(packets, key):
    return [(p["task"]["title"], a["source"], a["result"])
            for p in packets for a in p["attempts"] if a["id"] == key]


if __name__ == "__main__":
    packets = ledger()
    dedup = {a["id"]: a["result"] for p in packets for a in p["attempts"]}
    print(json.dumps(dict(dedup=dedup, rows=witnesses(packets, "trial.south")),
                     ensure_ascii=False))
