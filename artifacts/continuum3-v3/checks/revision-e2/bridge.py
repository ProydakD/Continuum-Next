"""Сверка 3.2 по незаменённым решениям 3.1. Не вызывает участников, не меняет снимки."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
sys.path.insert(0, str(BASE.parents[1]))

from experiments.continuum3_v3 import design, l, readers, series, stats
from experiments.continuum3_v3.codec import digest, file_hash, load, require, save, versions, wire
from experiments.continuum3_v3.e import DSL_VERSION
from experiments.continuum3_v3.h import journal, runner
from experiments.continuum3_v3.h.reader import NONE, OWN, SHARED, snapshot
from experiments.continuum3_v3.h.trial import manual

OLD = "73f9e35df83ce6c2f4dd6c0e0f88fa93e937109fc6ea8b74549c7cbd10bcb4ff"
CHANGED = {"design.py", "stats.py", "e/executor.py", "h/trial.py", "l/reading.py"}


def revision():
    old, new = load(BASE / "prereg.json"), design.prereg()
    v, w = old["versions"], new["versions"]
    require(digest(v) == OLD and DSL_VERSION == "e/2", "wrong revision")
    changed = {k for k in v["files"] if w["files"][k] != v["files"][k]}
    require(changed == CHANGED and w["files"].keys() == v["files"].keys()
            and dict(v, files=w["files"]) == w, "unexpected code change")
    require(wire(dict(old, design="3.2", revision=new["revision"], versions=w)) == wire(new),
            "preregistration changed")
    return {k: [v["files"][k], w["files"][k]] for k in sorted(changed)}


def replay_h(spec, data):
    planner = data["planner"]
    require(data["sha256"] == digest({k: v for k, v in data.items() if k != "sha256"}), "old H drift")
    require(data["spec_sha256"] == digest(spec), "H spec drift")
    counts = Counter()

    def compare(row, pairs, mode, anchor, delta=None):
        question = spec["questions"][row["number"] - 1]
        runner._replay(question, pairs, mode, planner, anchor, row, delta)
        counts["tasks"] += 1
        counts["executor" if mode.execute else "manual"] += 1
        if all(n["solved"] for n in row["nodes"]):
            observed = manual(row["graph"], [n["value"] for n in row["nodes"]])
            require(observed == row["value"] == row["target_y"], "observed arithmetic mismatch")
            counts["resolved"] += 1
        else:
            require(row["value"] is None and not row["solved"], "missing local values")
            counts["without_value"] += 1

    for row in data["common"]:
        compare(row, [], NONE, None)
    for name, mode in SHARED.items():
        window = snapshot(name)
        pairs = runner._groups(data["common"], data["unrelated"], window)
        anchor = data["snapshots"][window]["receipt"]["audit"]["anchor"]
        for row in data["shared"][name]:
            compare(row, pairs, mode, anchor)
    for name, mode in OWN.items():
        pairs, reopened, anchor = [], set(), None
        for row in data["own"][name]:
            delta = row["journal"] if mode.view != "none" else None
            compare(row, journal.active(pairs, reopened), mode, anchor, delta)
            if delta is not None:
                pairs.extend(journal.new_pairs(row))
                reopened.update(journal.resets(row))
                anchor = delta["receipt"]["audit"]["anchor"]
    require(counts["tasks"] == 448, "missing H trajectory")
    return counts


def replay_split(name):
    folder = BASE / name
    plan, inputs = load(folder / "plan.json"), load(folder / "inputs.json.gz")
    report = load(folder / "result.json")
    require(digest(plan["files"]) == OLD and digest(plan) == report["pin"]
            and plan["input_hash"] == digest(inputs) and len(inputs) == 8, "input drift")
    counts = Counter()
    for i, example in enumerate(inputs):
        unit = report["units"][i]

        def record(stage):
            path = series._path(folder, stage, i)
            require(file_hash(path) == unit["metrics"][stage]["sha256"], "record mismatch")
            return series._validated(folder, report["pin"], stage, i)["data"]

        data = record("reader")
        require(readers.audit(example["reader"], data) == unit["reader"], "reader result drift")

        class Snapshot:
            @staticmethod
            def snapshot():
                return data["snapshot"]

        for mode, old in data["arms"].items():
            replayed = readers._arm(mode, Snapshot(), old["input"])
            require(wire(replayed["plan"]) == wire(dict(old["plan"], dsl=DSL_VERSION))
                    and wire(replayed["action"]) == wire(old["action"]), "reader replay drift")
            counts["reader_plans"] += 1
            counts["reader_execution"] += mode in ("R2", "R3", "R4")
        counts.update(replay_h(example["history"], record("history")))
    require(wire(stats.selection([u["block"] for u in report["units"]], plan["authors"])) ==
            wire(report["decision"]), "admission changed")
    return dict(result=file_hash(folder / "result.json"), counts=counts, choice=report["decision"]["chosen"])


def replay_l():
    folder = BASE / "pilot"
    slots = load(folder / "slots.json")
    require(len(slots) == 48 and digest(slots) == load(folder / "plan.json")["inputs"], "pilot inputs changed")
    for slot in slots:
        stem = folder / "external" / f"slot-{slot['index']:02}"
        proposal = load(stem.with_suffix(".receipt"))["result"]["proposal"]
        decision = load(stem.with_suffix(".json"))["assessment"]
        require(wire(l.assess(slot, proposal)) == wire(decision), "reader score changed")
    return dict(assessments=len(slots), presentations=sum(
        len(json.loads(slot["request"]["input"])["rules"]) for slot in slots), api_calls=0)


def archive():
    path = BASE / "source-32.zip"
    current = versions()
    with ZipFile(path) as source:
        for name, checksum in current["files"].items():
            from hashlib import sha256
            require(sha256(source.read("experiments/continuum3_v3/" + name)).hexdigest() == checksum,
                    "3.2 source archive drift")
    return file_hash(path)


def main(action):
    proof = dict(changes=revision(), before=OLD, after=digest(versions()), pilot=replay_l(),
                 splits={name: replay_split(name) for name in ("open", "selection")})
    path = HERE / "replay.json"
    if action == "record":
        save(path, proof)
    require(wire(load(path)) == wire(proof), "replay mismatch")
    if action in ("register", "verify"):
        legacy = load(BASE / "clearance.json")
        reviews = {k: file_hash(BASE / "checks" / k) for k in ("V1/report.md", "V2/report.md")}
        require(legacy["version"] == OLD and legacy["reviewed"] == reviews
                and legacy["selection"] == proof["splits"]["selection"]["result"]
                and legacy["choice"] == proof["splits"]["selection"]["choice"], "legacy review drift")
        used = [s for group in ("open", "selection") for s in load(BASE / group / "plan.json")["inputs"]]
        require(used == legacy["used"] and len(used) == 16, "partition drift")
        new = dict(design="3.2", version=proof["after"], reviewed=reviews, selection=legacy["selection"],
                   used=used, choice=legacy["choice"], selection_version=OLD, archive=archive(),
                   evidence={name: file_hash(BASE / name) for name in [
                       "clearance.json", "checks/revision-e2/replay.json", "checks/revision-e2/bridge.py",
                       "checks/revision-e2/acceptance.json.gz", "checks/revision-e2/tests.txt",
                       "checks/revision-e2/decisions.md"]})
        if action == "register":
            save(BASE / "clearance-32.json", new)
        require(load(BASE / "clearance-32.json") == new, "revision review drift")
    print(wire(dict(version=proof["after"], pilot=proof["pilot"], **proof["splits"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["record", "register", "verify"])
    main(parser.parse_args().action)
