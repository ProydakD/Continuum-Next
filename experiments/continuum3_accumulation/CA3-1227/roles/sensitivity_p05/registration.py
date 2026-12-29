"""Freeze the closed test catalogue and runner before any supplemental observation."""
from pathlib import Path
import json
from p05_scope import (HERE, LAB, BRIDGE, SECRET, FROZEN, DESIGN, bridge, demand, digest, encode,
                       load_material, locked, put, read, sha, verified, version_sources)
from structure import condensed

TOOLS = ("p05_scope.py", "structure.py", "checks.py", "registration.py", "controls.py",
         "selection.py", "secondary.py", "seal.py", "test_checks.py", "PLAN.md", "PROTOCOL.md",
         "inventory.jsonl", "suites.jsonl", "static.json")
INPUTS = (BRIDGE / "bridge.py", BRIDGE / "check.cjs", BRIDGE / "run.cjs", BRIDGE / "freeze.py",
          BRIDGE / "lock.json", bridge._FOLDER / "index.json", FROZEN / "entries.jsonl")
CATALOG = HERE / "registration.json"


def bundle(step):
    demand(type(step) is int and step in DESIGN, "outside sample")
    return SECRET / f"set-{step:03d}.json"


def controls(entry, spec):
    path, files = version_sources(entry)
    result = {"S": {}, "R": {path: files["reference"]}}
    for arm in ("W", "A"):
        result[arm] = {path: spec["versions"][arm].encode()}
    demand(len({sha(body) for v in result.values() for body in v.values()} |
               {sha(files["visible"]), sha(files["wrong"])}) == 5, "distinct versions")
    return result


def signatures(edits):
    return digest({name: sha(body) for name, body in edits.items()})


def verify_inputs(registration):
    demand(Path(bridge.__file__).resolve() == BRIDGE / "bridge.py", "dedicated p05 process required")
    for path in INPUTS:
        verified(path, registration["inputs"][path.relative_to(LAB).as_posix()])
    for name in TOOLS:
        verified(HERE / name, registration["tools"][name])
    demand([item["step"] for item in registration["sample"]] == list(DESIGN), "sample mismatch")


def resolve(frozen, entry):
    demand(frozen["step"] == entry["step"] and frozen["key_sha"] == sha(entry["key"].encode())
           and digest(entry) == frozen["entry"], "entry mismatch")
    spec = json.loads(verified(bundle(entry["step"]), frozen["sha"]))
    demand(spec["step"] == entry["step"] and digest(spec["cases"]) == frozen["probes"], "probe mismatch")
    return spec


def register():
    enrollment = locked()
    samples = []
    for step in DESIGN:
        entry = enrollment[step - 1]
        spec = read(bundle(step))
        cases = spec["cases"]
        card, root, meta = load_material(entry)
        job = meta["check"]["admission"]
        suite = condensed((root / "hidden" / job["suite"]).read_text(encoding="utf-8"))
        before = condensed((root / "visible" / job["suite"]).read_text(encoding="utf-8"))
        vector, = job["vectors"]
        demand(spec["step"] == step == entry["step"] and spec["eligible"] == (step != 17) and
               all(1 <= spec[k] <= len(cases) for k in ("weak", "delta")), "design labels")
        demand({p["tag"] for p in cases} == {"P", "N", "G"} and
               len({digest(p["inputs"]) for p in cases}) == len(cases), "coverage")
        for p in cases:
            inputs, expectation = p["inputs"], p["expected"]
            plain = condensed(inputs["code"])
            demand(inputs["rule"] == job["rule"] and plain not in suite and plain not in before
                   and plain != condensed(vector["code"]), "reused probe")
            demand(expectation["count"] in (0, 1)
                   and (p["tag"] == "G" or expectation["count"] == int(p["tag"] == "P"))
                   and expectation.keys() <= {"count", "line", "column", "endLine", "endColumn",
                                               "origin", "fix", "fixes", "reject"}, "observation shape")
        edits = controls(entry, spec)
        samples.append(dict(step=step, entry=digest(entry), key_sha=sha(entry["key"].encode()),
                 eligible=spec["eligible"], sha=sha(bundle(step).read_bytes()), probes=digest(cases),
                 edits={arm: signatures(change) for arm, change in edits.items()},
                 expected_original=spec["prediction"],
                 expected_secondary={"S": 0, "R": int(step != 17), "W": 0, "A": 1},
                 delta=spec["delta"], weak=spec["weak"], categories=[p["tag"] for p in cases]))
    registration = dict(project="p05", total=200, repetitions=2, sample=samples,
               authoring=sha((SECRET / "design.py").read_bytes()),
               tools={name: sha((HERE / name).read_bytes()) for name in TOOLS},
               inputs={p.relative_to(LAB).as_posix(): sha(p.read_bytes()) for p in INPUTS})
    verify_inputs(registration)
    put(CATALOG, encode(registration) + b"\n")
    print("sealed", sha(CATALOG.read_bytes()), len(samples), sum(len(x["categories"]) for x in samples))


if __name__ == "__main__":
    register()
