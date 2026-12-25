"""V. Новый процесс. Ни эталона, ни ответов на пробы в запросе нет."""

import json
from pathlib import Path
import sys
from time import perf_counter_ns

from .evidence import digest, require, wire
from .memory import Memory
from .transfer_engine import infer, predict, presentation


PRIMARY = ("FULL", "DONOR", "EMPTY", "INDEX", "RULES")
# Для изменений только предъявления читается неизменяемый снимок, не чужой опыт.
VIEWS = {"NO_TRANSFER": "FULL", "NEAREST": "FULL", "DICT": "FULL", "DICT_EMPTY": "EMPTY",
         "NEUTRAL": "FULL", "MAP": "FULL", "MAP_EMPTY": "EMPTY", "SWAP": "FULL", "META": "FULL"}
STORES = PRIMARY + ("NO_CACHE", "NOISY", "WITHOUT_1", "WITHOUT_2", "WITHOUT_3")
BRANCHES = STORES + tuple(VIEWS)


def open_memory(root, name):
    mode = name if name in ("INDEX", "RULES") else "FULL"
    return Memory(root / name, mode=mode, batch_size=32, inference=name != "NO_CACHE")


def snapshot(memory, spec):
    facts = [memory.get(k) for k in memory.keys("fact")]
    hypothesis = infer(spec, facts)
    cached = memory.record("hypothesis")
    if cached:
        require(cached["value"] == hypothesis and set(cached["dependencies"]) == set(hypothesis["support"])
                and all(memory.valid(k, rev) for k, rev in cached["dependencies"].items()),
                "V: stale inference")
        hypothesis = cached["value"]
    return dict(spec=spec, facts=facts, hypothesis=hypothesis, cache=cached)


def read_targets(root: Path, commitments, variants, source_unit):
    snapshots, predictions, timings = {}, {}, {}
    for name in STORES:
        start = perf_counter_ns()
        with open_memory(root, name) as memory:
            opened = perf_counter_ns()
            item = snapshot(memory, commitments[name]["spec"])
            require(digest(item) == commitments[name]["sha256"], "V: snapshot changed on restart")
        timings[name] = dict(open_ns=opened - start, rebuild_check_ns=perf_counter_ns() - opened)
        snapshots[name] = item
    for branch in BRANCHES:
        view = snapshots[VIEWS.get(branch, branch)]
        start = perf_counter_ns()
        plans = []
        for variant in variants:
            packet = presentation(branch, dict(view, source_unit=source_unit), variant)
            plans.append({"input_hash": digest(packet), "proposal": predict(packet)})
        predictions[branch] = plans
        timings.setdefault(branch, {})["propose_ns"] = perf_counter_ns() - start
    return {"predictions": predictions, "timings": timings}


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(wire(read_targets(Path(sys.argv[1]), **request)))
