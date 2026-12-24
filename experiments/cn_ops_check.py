"""Пересчитать локальные замеры E6 из исходных строк, без повторного запуска стенда."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

from continuum_next.ledger import unique_fields
from experiments.cn_ops_scale import COLD, GRAPHS, ROUNDS, SIZES, WARM, require, timings


def _read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def _latency(sample, count, raw_seconds=None):
    values = sample["ms"]
    require(len(values) == count and all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in values),
            "invalid sample count or latency")
    calculated = timings(raw_seconds if raw_seconds is not None else [v / 1000 for v in values])
    require(sample == calculated, "latency summary differs from samples")
    return {key: value for key, value in calculated.items() if key != "ms"}


def _race(race):
    clients = race["clients"]
    require(race["rounds"] == ROUNDS and len(clients) == len({row["pid"] for row in clients}) == 5,
            "missing or repeated concurrent clients")
    require([row["actor"] for row in clients] == [f"client-{i}" for i in range(5)]
            and all(len(row["rows"]) == ROUNDS for row in clients), "missing rounds")
    groups = {"claimed": [], "conflict": [], "reader": []}
    for i in range(ROUNDS):
        names = [c["rows"][i][0] for c in clients]
        require(sorted(names[:2]) == ["claimed", "conflict"] and set(names[2:]) <= {"reader_rev1", "reader_rev2"},
                "expected one winning writer and three valid readers")
        for client in clients:
            name, elapsed = client["rows"][i]
            groups["reader" if name.startswith("reader") else name].append(elapsed)
    return {k: _latency(race["latency"][k], len(rows), rows) for k, rows in groups.items()}


def summary(root: Path) -> dict:
    ops = _read(root / "operations.json")
    require(ops["complete"] is True and ops["schema"] == "cn.operations/1", "incomplete operations")
    sources = {k: ops["clients"][k]["source"] for k in ("base", "start")}
    sources["candidate"] = ops["source"]
    driver = sha256(Path(__file__).with_name("cn_ops_scale.py").read_bytes()).hexdigest()
    require(driver == ops["drivers"]["cn_ops_scale.py"], "driver changed")
    output, references = {}, {}
    machine = None
    for name, digest in sources.items():
        scale = _read(root / f"scale-{name}.json")
        require(scale["complete"] is True and scale["schema"] == "cn.ops-scale/1"
                and scale["source"] == digest and scale["driver_sha256"] == driver
                and (scale["cold"], scale["warm"], scale["race_rounds"]) == (COLD, WARM, ROUNDS)
                and all(scale[k] == ops[k] for k in ("python", "sqlite")), "mixed series")
        environment = (scale["system"], scale["processor"], scale["cpu_count"])
        if machine is None:
            machine = environment
        require(machine == environment, "different hardware or system")
        require(tuple(row["size"] for row in scale["series"]) == SIZES, "missing or repeated size")
        output[name] = []
        for row in scale["series"]:
            size, warm = row["size"], row["warm"]
            require(set(warm) == {"bootstrap", "miss", *(f"handoff_{d}x{w}" for d, w in GRAPHS)}, "missing operation")
            require(row["events_after"] == row["audit"]["events"] + ROUNDS
                    and row["audit"]["tasks"] == size and row["audit"]["index_ready"], "unexpected journal")
            identity = (row["audit"]["anchor"], {k: v["result_sha256"] for k, v in warm.items()})
            require(references.setdefault(size, identity) == identity, "different history or results")
            cold = [c["seconds"] for c in row["cold_processes"]]
            output[name].append(dict(size=size, cold=_latency(row["cold_bootstrap"], COLD, cold),
                                     warm={k: _latency(v["timing"], WARM) for k, v in warm.items()},
                                     contention=_race(row["contention"])))
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(summary(parser.parse_args().directory), indent=2))
