"""Two passes over four precommitted controls. No participant input. Never run in parallel."""
import argparse
import datetime
import json
import sys
import time
from p05_scope import HERE, bridge, demand, encode, lines, locked, sha, verified
from registration import CATALOG, controls, resolve, signatures, verify_inputs
from checks import observe

LOG = HERE / "trials.jsonl"


def original(key, edits):
    # Read-only observation of the exact JSON already returned by the bridge parser.
    # This reveals exceptions versus assertions without replacing a judge or changing tests.
    captured = []
    parser = bridge._parse.__code__

    def see_return(frame, event, result):
        if event == "return" and frame.f_code is parser and isinstance(result, dict):
            captured.append(result)

    demand(sys.getprofile() is None, "dedicated process required")
    try:
        sys.setprofile(see_return)
        report = bridge.judge(key, edits)
    finally:
        sys.setprofile(None)
    evidence = report["evidence"]
    status = "technical"
    if evidence.get("complete"):
        demand(len(captured) == 1 and sha(encode(captured[0])+b"\n") == evidence["check_sha256"],
               "upstream diagnostics mismatch")
        suite = captured[0]["suite"]
        evidence["option_errors"] = suite.get("optionErrors", 0)
        evidence["other_error"] = "nonAssertion" in suite
        if not evidence["other_error"]:
            status = "pass" if report["success"] else "fail"
    return dict(status=status, reason=report["reason"], evidence=evidence)


def order(registry):
    for sample in registry["sample"]:
        for repeat in (1, 2):
            for arm in (("S", "R", "W", "A") if repeat == 1 else ("A", "W", "R", "S")):
                for kind in (("original", "secondary") if repeat == 1 else ("secondary", "original")):
                    yield dict(step=sample["step"], repeat=repeat, arm=arm, kind=kind)


def load_run(seal):
    reg = json.loads(verified(CATALOG, seal))
    verify_inputs(reg)
    tasks = list(order(reg))
    complete = lines(LOG) if LOG.exists() else []
    demand(len(complete) <= len(tasks) and all(
           row["trial"] == trial and row["registration"] == seal for row, trial in zip(complete, tasks)),
           "unrecognized trial prefix")
    return reg, tasks, complete


def run(seal):
    reg, tasks, done = load_run(seal)
    samples = {s["step"]: s for s in reg["sample"]}
    enroll = locked()
    begun = time.monotonic()
    for seq, trial in enumerate(tasks[len(done):], len(done)+1):
        step, arm = trial["step"], trial["arm"]
        entry = enroll[step-1]
        frozen = samples[step]
        spec = resolve(frozen, entry)
        edits = controls(entry, spec)[arm]
        demand(signatures(edits) == frozen["edits"][arm], "control mismatch")
        started = datetime.datetime.now(datetime.timezone.utc).isoformat()
        begin = time.monotonic()
        try:
            if trial["kind"] == "original":
                measured = original(entry["key"], edits)
            else:
                measured = observe(entry["key"], edits, spec["cases"])
        except bridge.InfrastructureError:
            with (HERE / "interruptions.jsonl").open("ab") as out:
                out.write(encode(dict(registration=seal, trial=trial,
                                 start=started, reason="bridge_infrastructure")) + b"\n")
            raise
        ms = round((time.monotonic()-begin)*1000)
        row = dict(registration=seal, trial=trial, start=started, ms=ms, result=measured)
        with LOG.open("ab") as out:
            out.write(encode(row)+b"\n")
        if seq % 16 == 0:
            print(seq, "/", len(tasks), "elapsed seconds", round(time.monotonic()-begun), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", metavar="REGISTRATION_SHA256", required=True)
    run(parser.parse_args().run)
