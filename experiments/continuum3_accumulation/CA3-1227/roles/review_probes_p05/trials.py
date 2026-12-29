"""Калибровка только заранее зафиксированных свидетелей; не загружает ответы участников."""
import argparse
import json
import sys
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import secondary as secondary  # noqa: E402

p = secondary.p
LAB, SECRET = secondary.LAB, secondary.SECRET
OUTPUT = HERE / "observations.jsonl"


def original(reg, key, edits, judge, bridge):
    try:
        decision = judge.judge(key, edits)
    except bridge.CandidateError:
        return {"technical": "candidate"}
    except Exception:
        return {"technical": "bridge"}
    try:
        if decision["reason"] == "candidate-error":
            return {"technical": "candidate"}
        proof = decision["evidence"]
        p.require(len(proof["observed"]) == proof["cases"] == reg["original"]["cases"], "primary cases")
        p.require(proof["judge"] == reg["judge"], "primary binding")
        return dict(observed=proof["digest"], success=decision["success"], reason=decision["reason"],
                    total=proof["cases"], failed=len(proof["failed"]), judge=proof["judge"],
                    invalid="invalid" in proof["observed"])
    except Exception:
        return {"technical": "protocol"}


def setup():
    seal, records = p.register()
    for prefix, digests in [(LAB, seal["lab"]), (SECRET, seal["private"])]:
        for name, expected in digests.items():
            f = prefix / name
            p.require(f.resolve().is_relative_to(prefix) and p.sha(f.read_bytes()) == expected, "source mismatch")
    judge = secondary.load_module("_p05_recheck_primary", LAB / "roles/probes_p05/probes.py")
    p.require(Path(judge.bridge.__file__).resolve() == LAB / "roles/bridge_p05/bridge.py", "wrong project")
    specs = judge.index()
    p.require(len(specs) == 40, "not 40 primary probes")
    keys = {p.sha(k.encode()): k for k in specs}
    for reg in records:
        key = keys[reg["key_sha"]]
        spec = specs[key]
        p.require(spec["judge"] == reg["judge"] and p.identity(spec) == p.identity(reg), "wrong primary")
        judge.describe(key)
        secondary.checked_inputs(reg, judge.bridge)
    return records, judge, keys


def edits_for(reg, arm, judge):
    if arm == "S":
        return {}
    part = "M" if arm == "P" else arm
    path = SECRET / "edits" / f"{reg['key_sha']}-{part}.json"
    spec = json.loads((SECRET / "packs" / (reg["key_sha"] + ".json")).read_bytes())
    original = judge.bridge.visible(spec["base_key"])
    edits = {name: original[name] + text.encode() for name, text in json.loads(path.read_bytes()).items()}
    p.require(judge.visible_hash(edits) == reg["edits"][arm], "wrong witness")
    return edits


def run_trial(reg, rep, arm, judge, keys):
    edits = edits_for(reg, arm, judge)
    start_ms = time.time_ns() // 1_000_000
    timer = time.monotonic_ns()
    if arm == "P":
        seen = original(reg, keys[reg["key_sha"]], edits, judge, judge.bridge)
    else:
        seen = secondary.run(reg, edits, judge.bridge)
    outcome = p.verdict(reg, arm, seen)
    return dict(binding=p.bind(reg, rep, arm), evidence=seen, result=outcome,
                start_ms=start_ms, elapsed_ms=(time.monotonic_ns() - timer) // 1_000_000)


def run(resume):
    records, judge, keys = setup()
    prior = p.rows(OUTPUT) if resume else []
    mode = "ab" if resume else "xb"
    p.require(len(prior) <= len(records) * len(p.ARMS) * 2, "too many receipts")
    with OUTPUT.open(mode) as stream:
        for pos, (reg, rep, arm) in enumerate(p.schedule(records)):
            if pos < len(prior):
                p.check_receipt(reg, rep, arm, prior[pos])
                continue
            receipt = run_trial(reg, rep, arm, judge, keys)
            stream.write(p.encode(receipt))
            stream.flush()
            if arm == "P" or receipt["result"]["status"] in ("review", "technical"):
                print(pos + 1, rep, reg["step"], reg["slot"], arm, receipt["result"]["status"], flush=True)


def close():
    mask, summary = p.recompute()
    for filename, payload in (("mask.json", mask), ("summary.json", summary)):
        with (HERE / filename).open("xb") as stream:
            stream.write(p.encode(payload))
    print("Selected:", len(mask["selected"]), "mask:", p.sha(p.encode(mask)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "resume", "close"))
    args = parser.parse_args()
    if args.command == "close":
        close()
    else:
        run(args.command == "resume")
