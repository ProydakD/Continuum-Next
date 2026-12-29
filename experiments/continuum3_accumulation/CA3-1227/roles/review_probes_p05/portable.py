"""Строго офлайн. Единственный корень ввода — папка этого файла."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
STEPS = (10, 25, 50, 100, 200)
SLOTS = [(step, slot) for step in STEPS for slot in range(1, 9)]
ARMS = ("S", "R", "A", "M", "P")
FLAGS = ("fatal", "malformed", "foreign", "level", "message", "autofix")
FAILURES = ("missing", "extra", "position", "autofix")
TAGS = ("source", "mutant", "edge", "edge", "scope", "scope", "legacy", "legacy")


def raw(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def encode(obj):
    return raw(obj) + b"\n"


def sha(body):
    return hashlib.sha256(body).hexdigest()


def is_sha(value):
    return isinstance(value, str) and len(value) == 64 and not set(value) - set("0123456789abcdef")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def rows(path):
    body = path.read_bytes()
    parsed = [json.loads(line) for line in body.splitlines()]
    require(body == b"".join(map(encode, parsed)), f"noncanonical file {path.name}")
    return parsed


def identity(row):
    return row["step"], row["slot"]


def local(name):
    require(name and Path(name).name == name and name not in {".", ".."}, "not a local file")
    path = HERE / name
    require(not path.is_symlink() and path.resolve().parent == HERE, "outside the evidence directory")
    return path


def verify_files(files):
    for name, digest in files.items():
        require(is_sha(digest) and sha(local(name).read_bytes()) == digest, f"checksum: {name}")


def check_sums():
    files = {}
    for line in local("SHA256SUMS").read_text("utf8").splitlines():
        digest, name = line.split("  ", 1)
        require(name not in files and name != "SHA256SUMS", "duplicate or recursive checksum")
        files[name] = digest
    needed = {"seal.json", "register.jsonl", "portable.py", "observations.jsonl", "mask.json",
              "summary.json", "PLAN.md", "comparison.jsonl", "pairing.json"}
    require(needed <= files.keys(), "missing checksums")
    verify_files(files)


def register():
    seal = json.loads(local("seal.json").read_bytes())
    require(seal["version"] == 1 and seal["project"] == "p05" and seal["rounds"] == 2, "wrong protocol")
    require(seal["arms"] == list(ARMS), "wrong arms")
    verify_files(seal["public"])
    reg = rows(local("register.jsonl"))
    require(list(map(identity, reg)) == SLOTS, "not the five complete octets")
    for field in ("key_sha", "probes", "task", "judge", "wire"):
        require(len({x[field] for x in reg if is_sha(x[field])}) == 40, "invalid binding: " + field)
    for x in reg:
        require(x["edits"]["P"] == x["edits"]["M"], "different mutant")
        require(x["edits"]["S"] == sha(encode({})), "nonempty baseline")
        require(len({x["wrong"], *x["edits"].values()}) == 5, "arm collision")
        require(all(is_sha(y) for y in [x["wrong"], *x["edits"].values()]), "edit digest")
        expected = x["targets"]
        tags = TAGS + (("neighbor", "neighbor") if x["slot"] in (5, 6) else ())
        require([v["tag"] for v in expected] == list(tags), "target tags")
        for i, t in enumerate(expected, 1):
            require(t["case"] == i and type(t["mark"]) is int and t["mark"] >= 0, "target marks")
            require((is_sha(t["loc"]) if i <= 6 else t["loc"] is None), "target locations")
        require(x["expect"]["S"] in FAILURES and x["expect"]["M"] in FAILURES, "missing content anchors")
        require(x["expect"]["P"] in ("pass", "fail") and type(x["clear"]) is bool, "preregistration")
    return seal, reg


def result(status, total, observed, issues):
    return dict(status=status, total=total, observed=observed, issues=issues)


def issue(case, tag, status, reason):
    return dict(case=case, tag=tag, status=status, reason=reason)


def technical(total, reason):
    return result("technical", total, None, [issue(0, "run", "technical", reason)])


def compare(t, v):
    require(set(v) == {"mark", "loc", "flags"} and type(v["mark"]) is int and v["mark"] >= 0, "witness mark")
    require(v["loc"] is None or is_sha(v["loc"]), "witness locations")
    require(v["flags"] == [x for x in FLAGS if x in v["flags"]], "noncanonical flags")
    if v["flags"]:
        kind = v["flags"][0]
        return ("review" if kind in {"fatal", "malformed"} else "fail"), kind
    if v["mark"] != t["mark"]:
        return "fail", "extra" if v["mark"] > t["mark"] else "missing"
    if v["loc"] != t["loc"]:
        return "fail", "position"
    return "pass", None


def verdict(reg, arm, evidence):
    """Пересчитать исход, не доверяя сохранённому статусу."""
    total = reg["original"]["cases"] if arm == "P" else len(reg["targets"])
    if "technical" in evidence:
        require(evidence["technical"] in ("bridge", "protocol", "candidate", "binding", "unavailable"), "technical")
        return technical(total, evidence["technical"])
    digest = evidence["observed"]
    require(is_sha(digest), "reply SHA")
    if arm == "P":
        require(evidence["judge"] == reg["judge"] and evidence["total"] == total, "original judge")
        failed = evidence["failed"]
        require(type(failed) is int and 0 <= failed <= total and type(evidence["invalid"]) is bool, "original counts")
        require(evidence["success"] == int(failed == 0), "original verdict")
        require(evidence["reason"] == ("diagnostics" if failed else "pass"), "original reason")
        if evidence["invalid"]:
            return result("review", total, digest, [issue(0, "primary", "review", "invalid")])
        issues = [issue(0, "primary", "fail", "diagnostics")] if failed else []
        return result("fail" if failed else "pass", total, digest, issues)
    issues = []
    for t, v in zip(reg["targets"], evidence["cases"], strict=True):
        status, reason = compare(t, v)
        if reason:
            issues.append(issue(t["case"], t["tag"], status, reason))
    status = "review" if any(i["status"] == "review" for i in issues) else "fail" if issues else "pass"
    return result(status, total, digest, issues)


def schedule(records):
    for rep in (1, 2):
        for reg in records:
            for arm in ARMS:
                yield reg, rep, arm


def bind(reg, rep, arm):
    return dict(step=reg["step"], slot=reg["slot"], key_sha=reg["key_sha"], rep=rep, arm=arm,
                edits=reg["edits"][arm], inputs=reg["judge"] if arm == "P" else reg["probes"])


def check_receipt(reg, rep, arm, receipt):
    require(receipt["binding"] == bind(reg, rep, arm), "schedule or binding mismatch")
    require(type(receipt["start_ms"]) is int and receipt["start_ms"] > 0 and
            type(receipt["elapsed_ms"]) is int and receipt["elapsed_ms"] >= 0, "missing trial time")
    decision = verdict(reg, arm, receipt["evidence"])
    require(decision == receipt["result"], "unreproducible verdict")
    return decision


def reasons_for(reg, pairs):
    reasons = []
    if not reg["clear"]:
        reasons.append("pre:ambiguous")
    for arm, pair in pairs.items():
        first, second = pair
        if first["evidence"] != second["evidence"] or first["result"] != second["result"]:
            reasons.append(arm + ":unstable")
        for r in pair:
            outcome = r["result"]
            status = outcome["status"]
            if status in ("technical", "review"):
                reasons.append(arm + ":" + status)
            elif arm in {"R", "A"} and status != "pass":
                reasons.append(arm + ":rejected")
            elif arm in {"S", "M"}:
                case = 1 if arm == "S" else 2
                if status != "fail":
                    reasons.append(arm + ":not-rejected")
                elif not any(i["case"] == case and i["reason"] == reg["expect"][arm] and
                             i["status"] == "fail" for i in outcome["issues"]):
                    reasons.append(arm + ":no-registered-reason")
    return sorted(set(reasons))


def calculate(records, receipts):
    groups = {identity(reg): {arm: [] for arm in ARMS} for reg in records}
    for (reg, rep, arm), r in zip(schedule(records), receipts, strict=True):
        check_receipt(reg, rep, arm, r)
        groups[identity(reg)][arm].append(r)
    slots, selected = [], []
    for reg in records:
        pairs = groups[identity(reg)]
        reasons = reasons_for(reg, pairs)
        key = {k: reg[k] for k in ("step", "slot", "key_sha", "probes")}
        outcomes = {a: [rec["result"]["status"] for rec in pair] for a, pair in pairs.items()}
        slots.append(dict(**key, reasons=reasons, admitted=not reasons, outcomes=outcomes,
                          receipts={a: [sha(encode(r)) for r in pair] for a, pair in pairs.items()}))
        if not reasons:
            selected.append(key)
    return dict(project="p05", slots=slots, selected=selected)


def describe(comparison, records, receipts, mask):
    require([identity(r) for r in comparison] == SLOTS, "comparison coverage")
    by_step = []
    for step in STEPS:
        current = [r for r in comparison if r["step"] == step]
        sub = [v for v in mask["slots"] if v["step"] == step]
        for c, m in zip(current, sub, strict=True):
            require(c["key_sha"] == m["key_sha"], "wrong comparison key")
        same = [v for v in sub if v["admitted"]]
        misses = [v for v in same if v["outcomes"]["P"] == ["pass", "pass"]]
        metrics = {}
        for field in ("visible_files", "editable", "target_lines", "test_lines", "task_bytes",
                      "core_bytes", "node_kinds", "facets", "exceptions", "positive", "multi",
                      "original_code_bytes", "old_checks", "neighbor_checks", "before", "after",
                      "ref_add", "ref_del", "ref_bytes", "alt_add", "alt_del", "alt_bytes",
                      "logic_bytes", "alt_logic_bytes", "logic_difference"):
            series = [r[field] for r in current]
            metrics[field] = dict(min=min(series), median=median(series), max=max(series))
        by_step.append(dict(step=step, selected=len(same), primary_pass_on_selected_mutants=len(misses),
                            metrics=metrics))
    return dict(steps=by_step, trials=len(receipts), selected=len(mask["selected"]),
                exclusions=dict(Counter(reason for r in mask["slots"] for reason in r["reasons"])),
                status={a: dict(Counter(r["result"]["status"] for r in receipts if r["binding"]["arm"] == a))
                        for a in ARMS},
                stable_arms=sum((k + ":unstable") not in a["reasons"] for a in mask["slots"] for k in ARMS),
                predictions_off=[list(identity(r)) for r, m in zip(records, mask["slots"], strict=True)
                                 if m["outcomes"]["P"] != [r["expect"]["P"]] * 2])


def recompute():
    seal, records = register()
    receipts = rows(local("observations.jsonl"))
    mask = calculate(records, receipts)
    mask["registration"] = seal["public"]["register.jsonl"]
    mask["observations"] = sha(local("observations.jsonl").read_bytes())
    summary = describe(rows(local("comparison.jsonl")), records, receipts, mask)
    return mask, summary


if __name__ == "__main__":
    check_sums()
    mask, summary = recompute()
    require(encode(mask) == local("mask.json").read_bytes(), "mask mismatch")
    require(encode(summary) == local("summary.json").read_bytes(), "summary mismatch")
    print("OK p05: 40 slots, %s observations, %s admitted, SHA256(mask)=%s" %
          (summary["trials"], len(mask["selected"]), sha(encode(mask))))
    for step in summary["steps"]:
        print("%3d: %s/8; primary pass among admitted mutants: %s" %
              (step["step"], step["selected"], step["primary_pass_on_selected_mutants"]))
