"""Deterministic strict mask from the frozen design, all measured controls and previous evidence."""
from collections import Counter
import json
from p05_scope import HERE, demand, digest, encode, lines, put, sha
from controls import LOG, load_run
from registration import CATALOG

MASK = HERE / "mask.json"
ARMS = ("S", "R", "W", "A")


def compare(frozen, witness, observations):
    def results(kind, arm):
        return [observations[kind, arm, r] for r in (1, 2)]

    excluded = set()
    actual, matrix = {}, {}
    if not frozen["eligible"]:
        excluded.add("boundary_ambiguous")
    for kind in ("original", "secondary"):
        actual[kind] = {}
        for arm in ARMS:
            first, second = results(kind, arm)
            stable = first == second
            if not stable:
                excluded.add(f"unstable_{kind}_{arm}")
            if first["status"] in ("review", "technical") or second["status"] in ("review", "technical"):
                excluded.add(f"unresolved_{kind}_{arm}")
            actual[kind][arm] = first["status"] if stable else "unstable"
            if kind == "original":
                evidence = first["evidence"]
                if evidence.get("complete"):
                    matrix[arm] = {"suite_failures": evidence["failures"],
                                   "options": evidence["option_errors"],
                                   "vector_pass": evidence["contract_passed"] == evidence["vectors"]}
                if arm in ("S", "R"):
                    baseline = witness["parent" if arm == "S" else "reference"]
                    if (first["status"] != ("fail" if arm == "S" else "pass") or
                            evidence.get("check_sha256") != baseline["check_sha256"]):
                        excluded.add(f"original_mismatch_{arm}")
                continue
            if any(issue["status"] != "fail" for issue in first["issues"]):
                excluded.add(f"unclassified_secondary_{arm}")
            if arm in ("S", "W"):
                anchor = frozen["delta" if arm == "S" else "weak"]
                if first["status"] != "fail" or not any(
                        reason["case"] == anchor and reason["status"] == "fail" for reason in first["issues"]):
                    excluded.add(f"missing_anchor_{arm}")
            elif first["status"] != "pass":
                excluded.add(f"not_accepted_{arm}")
    missed = actual["original"]["W"] == "pass" and actual["secondary"]["W"] == "fail"
    narrowed = actual["original"]["A"] == "fail" and actual["secondary"]["A"] == "pass"
    assertion = witness["parent"]["failures"] > witness["parent"]["option_errors"]
    return dict(step=frozen["step"], key_sha=frozen["key_sha"], probes=frozen["probes"],
                strict=not excluded, assertions_only=not excluded and assertion,
                excluded=sorted(excluded), statuses=actual, original=matrix,
                missed=missed, narrowed=narrowed)


def compute():
    seal = sha(CATALOG.read_bytes())
    registered, tasks, done = load_run(seal)
    demand(len(tasks) == len(done) == 800, "incomplete measurement")
    evidence = lines(HERE / "inventory.jsonl")
    measured = {(r["trial"]["step"], r["trial"]["kind"], r["trial"]["arm"], r["trial"]["repeat"]):
                r["result"] for r in done}
    results = []
    for sample in registered["sample"]:
        step = sample["step"]
        results.append(compare(sample, evidence[step-1]["witness"],
                               {k[1:]: v for k, v in measured.items() if k[0] == step}))
    strict = [r for r in results if r["strict"]]
    assertions = [r for r in results if r["assertions_only"]]
    mask = dict(registration=seal, observations=sha(LOG.read_bytes()), adjudication=digest(results),
                selected=[{k: row[k] for k in ("step", "key_sha", "probes", "assertions_only")} for row in strict])
    return mask, results, done, assertions


def summarize(group):
    outcomes = {kind: {arm: dict(Counter(r["statuses"][kind][arm] for r in group))
                      for arm in ARMS} for kind in ("original", "secondary")}
    return dict(n=len(group), statuses=outcomes, missed=[r["step"] for r in group if r["missed"]],
                narrowed=[r["step"] for r in group if r["narrowed"]],
                union=[r["step"] for r in group if r["missed"] or r["narrowed"]])


if __name__ == "__main__":
    mask, rows, done, assertion_rows = compute()
    summary = dict(all=summarize(rows), strict=summarize([r for r in rows if r["strict"]]),
                   assertions_only=summarize(assertion_rows), runs=len(done),
                   elapsed_ms=sum(r["ms"] for r in done),
                   exclusions={str(r["step"]): r["excluded"] for r in rows if r["excluded"]})
    put(HERE / "evaluation.jsonl", b"".join(encode(r)+b"\n" for r in rows))
    put(HERE / "summary.json", encode(summary)+b"\n")
    put(MASK, encode(mask)+b"\n")
    print(json.dumps(summary, indent=2))
    print("mask", sha(MASK.read_bytes()))
