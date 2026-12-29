"""Read-only Python 3.12 stdlib verifier for the anonymized p05 sensitivity package."""
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
REGISTRATION = "0cfcd629c91c073ecc9a940a939fcde6d16e7a4afbda3a0e35e2730b26c4c14b"
SAMPLE = tuple(range(1, 201, 4))
ARMS = "SRWA"
KINDS = ("original", "secondary")
HEX = re.compile(r"[0-9a-f]{64}")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def checksum(body):
    return sha256(body).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def validate_manifest():
    listing = (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    indexed = {}
    for line in listing:
        expected, name = line.split("  ", 1)
        require(HEX.fullmatch(expected) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name)
                and name not in indexed and name != "SHA256SUMS", "manifest entry")
        indexed[name] = expected
    require(indexed.get("registration.json") == REGISTRATION and "portable.py" in indexed, "registration anchor")
    for name in ("trials.jsonl", "evaluation.jsonl", "summary.json", "mask.json"):
        require(name in indexed, "missing evidence")
    for name, expected in indexed.items():
        path = ROOT / name
        require(not path.is_symlink() and path.is_file() and checksum(path.read_bytes()) == expected,
                "manifest mismatch: " + name)
    return indexed


def document(name):
    return json.loads((ROOT / name).read_bytes())


def rows(name):
    raw = (ROOT / name).read_bytes()
    return [json.loads(line) for line in raw.splitlines()]


def protocol(registration, indexed):
    require(registration["project"] == "p05" and registration["total"] == 200 and
            registration["repetitions"] == 2, "wrong study")
    require(all(indexed.get(k) == v for k, v in registration["tools"].items()), "registered files")
    sample = registration["sample"]
    require(tuple(s["step"] for s in sample) == SAMPLE and len({s["key_sha"] for s in sample}) == 50,
            "systematic selection")
    require(sum(len(s["categories"]) for s in sample) == 260, "probe denominator")
    for s in sample:
        require(set(s["categories"]) == {"P", "N", "G"} and s["eligible"] == (s["step"] != 17),
                "case categories")
        require(all(1 <= s[k] <= len(s["categories"]) for k in ("weak", "delta")), "invalid anchor")
        require(all(HEX.fullmatch(s[k]) for k in ("key_sha", "entry", "sha", "probes")), "probe binding")
        require(set(s["edits"]) == set(ARMS) and len(set(s["edits"].values())) == 4, "control arms")
    inventory = rows("inventory.jsonl")
    require([r["step"] for r in inventory] == list(range(1, 201)), "static inventory")
    for item in inventory:
        require(item["sample"] == (item["step"] in SAMPLE), "inventory membership")
        for arm, witness in item["witness"].items():
            require(witness["equal_raw"] and (witness["failures"] == 0) == (arm == "reference")
                    and 0 <= witness["option_errors"] <= witness["failures"] <= item["tests"]
                    and HEX.fullmatch(witness["check_sha256"]), "historical witness")
    return sample, inventory


def validate_original(result, tests):
    evidence = result["evidence"]
    if not evidence.get("complete"):
        require(result["status"] == "technical" and result["reason"] in ("proposal_failed", "incomplete"),
                "unclassified incomplete trial")
        return
    require(evidence["runs"] == tests and evidence["vectors"] == 1
            and evidence["contract_passed"] in (0, 1)
            and 0 <= evidence["option_errors"] <= evidence["failures"] <= tests
            and HEX.fullmatch(evidence["check_sha256"]), "original evidence")
    passed = evidence["failures"] == 0 and evidence["contract_passed"] == 1
    verdict = "technical" if evidence["other_error"] else ("pass" if passed else "fail")
    require(result["status"] == verdict and result["reason"] == ("accepted" if passed else "behavior"),
            "original verdict")


def validate_secondary(result, categories):
    require(result["total"] == len(categories), "probe total")
    reasons = {
        "technical": {"parse_or_config", "fix_utf16", "fix_structure", "fix_range", "candidate_execution"},
        "fail": {"count", "line", "column", "endLine", "endColumn", "origin", "missing_fix", "incorrect_fix"},
        "review": {"unclassified_fix", "unclassified_location"}
    }
    states = set()
    for issue in result["issues"]:
        state = issue["status"]
        states.add(state)
        require(state in reasons and issue["reason"] in reasons[state], "probe reason")
        if issue["reason"] == "candidate_execution":
            require(issue["case"] is None and issue["tag"] is None and result["observed"] is None,
                    "candidate execution")
        else:
            index = issue["case"]
            require(type(index) is int and 1 <= index <= len(categories)
                    and issue["tag"] == categories[index-1], "probe index")
    if result["observed"] is not None:
        require(HEX.fullmatch(result["observed"]), "observation digest")
    else:
        require(states == {"technical"}, "observation missing")
    verdict = next((state for state in ("technical", "fail", "review") if state in states), "pass")
    require(result["status"] == verdict, "secondary verdict")


def trials(sample, inventory, receipts):
    require(len(receipts) == 800, "expected exactly 800 primary records")
    loaded = {}
    position = 0
    for spec in sample:
        step = spec["step"]
        for repeat in (1, 2):
            for arm in (ARMS if repeat == 1 else ARMS[::-1]):
                for kind in (KINDS if repeat == 1 else KINDS[::-1]):
                    row = receipts[position]
                    position += 1
                    expected = dict(step=step, repeat=repeat, arm=arm, kind=kind)
                    require(row["registration"] == REGISTRATION and encode(row["trial"]) == encode(expected),
                            f"unexpected trial {position}")
                    require(type(row["ms"]) is int and row["ms"] >= 0 and
                            datetime.fromisoformat(row["start"]).utcoffset() == timedelta(0), "trial time")
                    result = row["result"]
                    if kind == "original":
                        validate_original(result, inventory[step-1]["tests"])
                    else:
                        validate_secondary(result, spec["categories"])
                    loaded[step, kind, arm, repeat] = result
    return loaded


def recompute(spec, prior, measured):
    step = spec["step"]
    reasons = set() if spec["eligible"] else {"boundary_ambiguous"}
    statuses = {k: {} for k in KINDS}
    historical = {}
    for arm in ARMS:
        for kind in KINDS:
            one, two = (measured[step, kind, arm, r] for r in (1, 2))
            same = encode(one) == encode(two)
            statuses[kind][arm] = one["status"] if same else "unstable"
            if not same:
                reasons.add(f"unstable_{kind}_{arm}")
            if not {one["status"], two["status"]} <= {"pass", "fail"}:
                reasons.add(f"unresolved_{kind}_{arm}")
        original = measured[step, "original", arm, 1]
        evidence = original["evidence"]
        if evidence.get("complete"):
            historical[arm] = {"suite_failures": evidence["failures"], "options": evidence["option_errors"],
                               "vector_pass": evidence["contract_passed"] == 1}
        if arm in "SR":
            witness = prior["parent" if arm == "S" else "reference"]
            if (evidence.get("check_sha256") != witness["check_sha256"] or
                    original["status"] != ("fail" if arm == "S" else "pass")):
                reasons.add("original_mismatch_" + arm)
        secondary = measured[step, "secondary", arm, 1]
        violations = {v["case"] for v in secondary["issues"] if v["status"] == "fail"}
        if any(v["status"] in {"technical", "review"} for v in secondary["issues"]):
            reasons.add("unclassified_secondary_" + arm)
        if arm in "SW":
            if secondary["status"] != "fail" or spec[{"S":"delta","W":"weak"}[arm]] not in violations:
                reasons.add("missing_anchor_" + arm)
        elif secondary["status"] != "pass":
            reasons.add("not_accepted_" + arm)
    schema_only = prior["parent"]["failures"] == prior["parent"]["option_errors"]
    original, secondary = (statuses[kind] for kind in KINDS)
    return dict(step=step, key_sha=spec["key_sha"], probes=spec["probes"], strict=not reasons,
                assertions_only=not (schema_only or reasons), excluded=sorted(reasons), statuses=statuses,
                original=historical, missed=(original["W"], secondary["W"]) == ("pass", "fail"),
                narrowed=(original["A"], secondary["A"]) == ("fail", "pass"))


def aggregate(group):
    outcomes = {}
    for kind in KINDS:
        outcomes[kind] = {}
        for arm in ARMS:
            outcomes[kind][arm] = dict(Counter(r["statuses"][kind][arm] for r in group))
    missed = [r["step"] for r in group if r["missed"]]
    narrowed = [r["step"] for r in group if r["narrowed"]]
    return dict(n=len(group), statuses=outcomes, missed=missed, narrowed=narrowed,
                union=sorted(set(missed + narrowed)))


def verify():
    hashes = validate_manifest()
    sample, inventory = protocol(document("registration.json"), hashes)
    receipts = rows("trials.jsonl")
    measured = trials(sample, inventory, receipts)
    evaluations = [recompute(s, inventory[s["step"]-1]["witness"], measured) for s in sample]
    require(encode(evaluations) == encode(rows("evaluation.jsonl")), "adjudication mismatch")
    strict = [r for r in evaluations if r["strict"]]
    assertions = [r for r in strict if r["assertions_only"]]
    selection = [{k: r[k] for k in ("step", "key_sha", "probes", "assertions_only")} for r in strict]
    mask = dict(registration=REGISTRATION, observations=hashes["trials.jsonl"],
                adjudication=checksum(encode(evaluations)), selected=selection)
    require(encode(mask) == encode(document("mask.json")), "strict mask mismatch")
    summary = dict(all=aggregate(evaluations), strict=aggregate(strict), assertions_only=aggregate(assertions),
                   runs=len(measured), elapsed_ms=sum(r["ms"] for r in receipts),
                   exclusions={str(r["step"]): r["excluded"] for r in evaluations if not r["strict"]})
    require(encode(summary) == encode(document("summary.json")), "summary mismatch")
    return dict(ok=True, trials=len(measured), sample=len(sample), strict=len(strict),
                assertions_only=len(assertions), missed=len(summary["strict"]["missed"]),
                narrowed=len(summary["strict"]["narrowed"]), mask=hashes["mask.json"])


if __name__ == "__main__":
    try:
        print(json.dumps(verify(), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as err:
        raise SystemExit(f"verification failed: {err}") from None
