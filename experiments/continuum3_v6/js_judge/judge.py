"""IV/1. Решение основывается на поведении, SHA идентифицирует вход и первую сдачу."""

from datetime import datetime, timezone
import json
from pathlib import Path

from .sandbox import FLAGS, IMAGE, digest, encode, observe
from .visible import EXAMPLES, apply_patch, read_tree, tree_hash


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, obj):
    with path.open("xb") as target:
        target.write(encode(obj))


def lines(path, rows):
    with path.open("xb") as target:
        for row in rows:
            target.write(encode(row) + b"\n")


def manifest(cases, plan):
    if set(cases) != set(plan):
        raise ValueError("case set mismatch")
    for item in plan.values():
        if {test[0] for test in item["tests"]} != {"boundary", "compatibility", "regression"}:
            raise ValueError("incomplete coverage")
    source = Path(__file__).parent
    return {
        "schema": "IV/judge/1", "image": IMAGE, "docker_flags": list(FLAGS),
        "sources": {name: digest((source / name).read_bytes())
                    for name in ("driver.cjs", "sandbox.py", "visible.py", "judge.py",
                                 "block.py", "__main__.py", "__init__.py")},
        "plan_sha256": digest(encode(plan)), "public_sha256": digest(encode(EXAMPLES)),
        "corpus": {case: item["snapshot"] for case, (item, _) in cases.items()},
    }


def decoy(files, spec):
    name, before, after = spec["edit"]
    source = files[name].decode()
    if source.count(before) != 1 or before == after:
        raise ValueError("negative control no longer applies")
    return {name: source.replace(before, after)}


def reference(files, root):
    target = read_tree(root)
    if set(target) != set(files):
        raise ValueError("reference changes file set")
    patch = {p: b.decode() for p, b in target.items() if b != files[p]}
    if not patch or apply_patch(files, patch) != target:
        raise ValueError("reference inaccessible")
    return patch


def measure(case, files, tests, baseline=()):
    inputs, expected = zip(EXAMPLES[case], *(test[1:] for test in tests))
    result = observe(files, inputs)
    values = result.get("values")
    failures = [i for i, correct in enumerate(expected)
                if values is None or encode(values[i]) != encode(correct)]
    return {
        "case": case, "tree": tree_hash(files), "measurement": result,
        "visible_pass": 0 not in failures, "hidden_failed": [i for i in failures if i],
        "failed": failures, "new_failed": sorted(set(failures).difference(baseline)),
        "accepted": not failures,
    }


def control_block(out, cases, plan, references=None, frozen=None):
    """Фиксация: только базы. Затем две независимые тройки на свежих контейнерах."""
    patches = {}
    assignments = []
    for case, (item, files) in cases.items():
        controls = {"baseline": {}}
        if references is not None:
            controls["decoy"] = decoy(files, plan[case])
            controls["reference"] = reference(files, references / case / "ref")
        for arm, patch in controls.items():
            patches[case, arm] = patch
            for repeat in range(1 if references is None else 2):
                assignments.append({
                    "project": item["project"], "case": case, "arm": arm, "repeat": repeat,
                    "snapshot": item["snapshot"], "patch_sha256": digest(encode(patch)),
                })
    lines(out / "assignments.jsonl", assignments)
    results = {}
    baseline = {} if frozen is None else frozen["baseline"]
    with (out / "events.jsonl").open("xb") as events:
        for assignment in assignments:
            case, arm = assignment["case"], assignment["arm"]
            files = apply_patch(cases[case][1], patches[case, arm])
            result = measure(case, files, plan[case]["tests"], baseline.get(case, ()))
            event = {
                **assignment, "step": 1, "input_sha256": result["measurement"]["stdin_sha256"],
                "utc": now(), "action": "node", "cost_ns": result["measurement"]["elapsed_ns"],
                "result": result, "violations": [] if "values" in result["measurement"] else ["no_evidence"],
            }
            events.write(encode(event) + b"\n")
            events.flush()
            results.setdefault((case, arm), []).append(result)
    return results


def freeze(out, cases, plan):
    definition = manifest(cases, plan)
    for case, (_, files) in cases.items():
        apply_patch(files, decoy(files, plan[case]))
    write(out / "manifest.json", definition)
    results = control_block(out, cases, plan)
    baseline = {}
    for (case, _), (row,) in results.items():
        if "values" not in row["measurement"] or row["visible_pass"]:
            raise ValueError("baseline not reproduced")
        baseline[case] = row["failed"]
    frozen = {"utc": now(), "manifest": definition, "baseline": baseline}
    write(out / "frozen.json", frozen)
    return {"frozen_sha256": digest(encode(frozen)), "manifest_sha256": digest(encode(definition))}


def validate_freeze(cases, plan, frozen_path, signature):
    raw = frozen_path.read_bytes()
    if digest(raw) != signature:
        raise ValueError("freeze seal mismatch")
    frozen = json.loads(raw)
    if frozen["manifest"] != manifest(cases, plan):
        raise ValueError("test or snapshot drift")
    return frozen


def calibrate(out, cases, plan, frozen, references):
    results = control_block(out, cases, plan, references, frozen)
    checks = {"baseline_rejected": 0, "decoy_visible_pass_hidden_fail": 0, "reference_pass": 0,
              "reproducible_pairs": 0, "isolated_successful_exits": 0}
    for (case, arm), (first, second) in results.items():
        checks["isolated_successful_exits"] += sum(
            "values" in row["measurement"] for row in (first, second))
        checks["reproducible_pairs"] += (
            first["tree"] == second["tree"] and first["failed"] == second["failed"] and
            first["measurement"]["stdout_stderr_sha256"] == second["measurement"]["stdout_stderr_sha256"]
        )
        if arm == "baseline":
            checks["baseline_rejected"] += (
                not first["visible_pass"] and first["failed"] == frozen["baseline"][case])
        elif arm == "decoy":
            checks["decoy_visible_pass_hidden_fail"] += (
                first["visible_pass"] and bool(first["hidden_failed"]))
        else:
            checks["reference_pass"] += first["accepted"]
    size = len(cases)
    return {
        "utc": now(), "tasks": size, "counts": checks,
        "frozen_sha256": digest(encode(frozen)), "manifest_sha256": digest(encode(frozen["manifest"])),
        "assignments_sha256": digest((out / "assignments.jsonl").read_bytes()),
        "events_sha256": digest((out / "events.jsonl").read_bytes()),
        "ok": (checks["isolated_successful_exits"] == size * 6 and
               checks["reproducible_pairs"] == size * 3 and
               checks["baseline_rejected"] == checks["decoy_visible_pass_hidden_fail"] ==
               checks["reference_pass"] == size),
    }
