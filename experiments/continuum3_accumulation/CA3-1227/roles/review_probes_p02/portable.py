"""Офлайн-проверка p02. Стандартная библиотека, только локальные обезличенные данные."""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median


HERE = Path(__file__).resolve().parent
STEPS = (10, 25, 50, 100, 200)
TAGS = ("focus", "edge", "adjacent", "cross")
ARMS = ("S", "R", "A", "M", "P")
TARGET = {"S": "fail", "R": "pass", "A": "pass", "M": "fail", "P": "either"}
COORDINATES = [(k, s) for k in STEPS for s in range(1, 9)]
HEX = re.compile("[0-9a-f]{64}")
SPECIAL = {"missing", "parse", "exception", "mutation", "type", "timeout", "technical"}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def sha(raw):
    return sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def is_sha(value):
    return type(value) is str and bool(HEX.fullmatch(value))


def identity(row):
    return {k: row[k] for k in ("step", "slot", "key_sha", "probes")}


def check_registry(reg):
    require(reg["schema"] == 1 and reg["target"] == TARGET, "protocol")
    require(reg["attempts"] == 2 and reg["calls"] == 2, "repeat plan")
    require(all(is_sha(v) for v in reg["sources"].values()), "source commitments")
    for filename, digest in reg["code"].items():
        require(Path(filename).name == filename and filename.endswith(".py"), "code path")
        require(sha((HERE / filename).read_bytes()) == digest, "changed code: " + filename)
    require(sha((HERE / "PLAN.md").read_bytes()) == reg["plan"], "plan")
    rows = reg["rows"]
    require([(r["step"], r["slot"]) for r in rows] == COORDINATES, "positions")
    for key in ("key_sha", "probes", "task", "judge", "package"):
        require(len({r[key] for r in rows}) == 40 and all(is_sha(r[key]) for r in rows), key)
    expected = []
    for r in rows:
        require(type(r["clear"]) is bool and r["basis"], "admissibility")
        require(list(c["tag"] for c in r["cases"]) == list(TAGS), "case plan")
        require(set(r["edits"]) == set(ARMS[:-1]) and len(set(r["edits"].values())) == 4, "distinct arms")
        require(all(is_sha(x) for x in r["edits"].values()), "edit commitments")
        require(is_sha(r["wrong"]) and r["wrong"] not in r["edits"].values(), "original wrong")
        require(r["primary"] == 5 and r["shared"] >= 1, "primary scope")
        require(r["new_overlap"] == 0, "input independence")
        expected.extend(c["expect"] for c in r["cases"])
    require(len(set(expected)) == 160 and all(is_sha(v) for v in expected), "answers")


def check_pair(pair, expected):
    require(type(pair) is list and len(pair) == 2, "case call count")
    for v in pair:
        require(type(v) is str and (v in SPECIAL or is_sha(v)), "invalid response mark")
    v, w = pair
    for problem in ("technical", "timeout", "parse"):
        if problem in pair:
            return "technical", problem
    if v != w:
        return "review", "discordant"
    if v == "exception":
        return "review", v
    if v in {"missing", "mutation", "type"}:
        return "fail", v
    return ("pass", "exact") if v == expected else ("fail", "value")


def evaluate(cases, marks):
    require(type(marks) is list and len(cases) == len(marks), "case count")
    issues = []
    for i, (case, pair) in enumerate(zip(cases, marks), 1):
        status, reason = check_pair(pair, case["expect"])
        if status != "pass":
            issues.append(dict(case=i, tag=case["tag"], status=status, reason=reason))
    states = {issue["status"] for issue in issues}
    status = next((s for s in ("technical", "review", "fail") if s in states), "pass")
    observed = None if status == "technical" else sha(encode(marks))
    return dict(status=status, total=len(cases), observed=observed, issues=issues)


def primary_status(data):
    require(set(data) == {"success", "reason", "results"}, "primary response")
    marks = data["results"]
    require(type(marks) is list and type(data["success"]) is int and data["success"] in (0, 1),
            "primary verdict")
    require(data["reason"] in ("pass", "mismatch", "unstable", "technical", "candidate_error"),
            "primary reason")
    require(all(type(s) is str and re.fullmatch(r"ok|missing|error|timeout|(?:behavior|mutation|parse)-[1-5]", s)
                for s in marks), "primary mark")
    if len(marks) != 3 or data["reason"] in ("technical", "candidate_error"):
        return "technical"
    if len(set(marks)) != 1 or data["reason"] == "unstable":
        return "review"
    if marks[0] == "ok" and data["success"] == 1 and data["reason"] == "pass":
        return "pass"
    if marks[0].startswith("behavior-") and data["success"] == 0 and data["reason"] == "mismatch":
        return "fail"
    return "technical"


def schedule(rows):
    for attempt in (1, 2):
        for row in rows:
            for arm in ARMS:
                yield row, arm, attempt


def label(reg_hash, row, arm, attempt):
    return dict(register=reg_hash, step=row["step"], slot=row["slot"], key_sha=row["key_sha"],
                attempt=attempt, arm=arm, edits=row["edits"]["M" if arm == "P" else arm],
                control=row["judge"] if arm == "P" else row["probes"])


def verify_receipt(receipt, expected, row):
    require(set(receipt) == {"input", "utc", "ms", "raw", "status"}, "receipt structure")
    require(encode(receipt["input"]) == encode(expected), "identity")
    require(type(receipt["ms"]) is int and receipt["ms"] >= 0, "duration")
    require(datetime.fromisoformat(receipt["utc"]).tzinfo is not None, "UTC")
    result = receipt["raw"]
    if expected["arm"] == "P":
        status = primary_status(result)
    else:
        status = evaluate(row["cases"], result)["status"]
    require(status == receipt["status"], "verdict not derived from evidence")


def classify(row, records):
    reasons = []
    if not row["clear"]:
        reasons.append("scope:" + row["basis"])
    outcomes = {}
    witness = {}
    for arm in ARMS:
        a, b = records[arm]
        if a["raw"] != b["raw"]:
            outcomes[arm] = "unstable"
            reasons.append(arm + ":unstable")
        else:
            status = a["status"]
            outcomes[arm] = status
            if (status not in {"pass", "fail"} or TARGET[arm] not in ("either", status)):
                reasons.append(arm + ":" + status)
            if arm != "P":
                issues = evaluate(row["cases"], a["raw"])["issues"]
                if issues:
                    witness[arm] = [dict(case=item["case"], reason=item["reason"]) for item in issues]
                if arm == "S" and [v["reason"] for v in issues] != ["missing"] * len(TAGS):
                    reasons.append("S:missing-not-shown")
                if arm == "M" and not any(v["tag"] == "focus" and v["reason"] == "value" for v in issues):
                    reasons.append("M:focus-not-shown")
    stamp = sha(encode([v for arm in ARMS for v in records[arm]]))
    return dict(**identity(row), eligible=not reasons, reasons=reasons, outcomes=outcomes,
                witness=witness, receipts=stamp)


def derive(reg, reg_hash, receipts, receipts_hash):
    rows = reg["rows"]
    records = defaultdict(lambda: defaultdict(list))
    for item, params in zip(receipts, schedule(rows), strict=True):
        row, arm, attempt = params
        verify_receipt(item, label(reg_hash, row, arm, attempt), row)
        require(item["utc"] >= reg["frozen_utc"], "observation before registration")
        records[row["key_sha"]][arm].append(item)
    all_rows = [classify(row, records[row["key_sha"]]) for row in rows]
    selected = [identity(v) for v in all_rows if v["eligible"]]
    return dict(register=reg_hash, observations=receipts_hash, rows=all_rows, selected=selected)


def distribution(values):
    return dict(min=min(values), max=max(values), median=median(values), total=sum(values))


def describe(reg, mask):
    result = {}
    for step in STEPS:
        rows = [r for r in reg["rows"] if r["step"] == step]
        public = [r for r in mask["rows"] if r["step"] == step]
        stats = {key: distribution([row["metrics"][key] for row in rows]) for key in rows[0]["metrics"]}
        result[str(step)] = dict(
            selected=sum(r["eligible"] for r in public),
            original_on_new_wrong=dict(Counter(r["outcomes"]["P"] for r in public)),
            exclusions=dict(Counter(c for r in public for c in r["reasons"])),
            metrics=stats)
    pairs = []
    for a in reg["rows"]:
        if a["step"] != 50:
            continue
        for b in reg["rows"]:
            if b["step"] != 200 or a["class"] != b["class"]:
                continue
            same = [k for k in ("family", "mechanism", "action", "shape", "dialect", "subject") if a[k] == b[k]]
            pairs.append(dict(slots=[a["slot"], b["slot"]], same=same,
                              aligned=all(x in same for x in ("mechanism", "action", "subject"))))
    return dict(
        positions=len(mask["rows"]), selected=len(mask["selected"]),
        original_on_new_wrong=dict(Counter(r["outcomes"]["P"] for r in mask["rows"])),
        excluded=dict(Counter(c for r in mask["rows"] for c in r["reasons"])),
        selected_original=dict(Counter(r["outcomes"]["P"] for r in mask["rows"] if r["eligible"])),
        milestones=result, within_class_50_200=pairs)


def parse_lines(raw):
    result = [json.loads(line) for line in raw.splitlines()]
    require(raw == b"".join(encode(r) + b"\n" for r in result), "noncanonical receipts")
    return result


def reproduce():
    manifest = (HERE / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    files = set()
    for line in manifest:
        digest, name = line.split("  ", 1)
        require(re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+", name) and name not in files, "manifest path")
        require(sha((HERE / name).read_bytes()) == digest, "file digest: " + name)
        files.add(name)
    required = {"PLAN.md", "README.md", "REGISTER.json", "observations.jsonl", "mask.json", "summary.json"}
    raw = (HERE / "REGISTER.json").read_bytes()
    reg = json.loads(raw)
    require(required | set(reg["code"]) <= files, "manifest coverage")
    check_registry(reg)
    observations = (HERE / "observations.jsonl").read_bytes()
    receipts = parse_lines(observations)
    mask = derive(reg, sha(raw), receipts, sha(observations))
    require((HERE / "mask.json").read_bytes() == encode(mask) + b"\n", "mask")
    summary = describe(reg, mask)
    require((HERE / "summary.json").read_bytes() == encode(summary) + b"\n", "summary")
    return dict(ok=True, register=sha(raw), receipts=len(receipts), selected=summary["selected"],
                by_step={k: v["selected"] for k, v in summary["milestones"].items()},
                original_on_new_wrong=summary["original_on_new_wrong"])


if __name__ == "__main__":
    print(encode(reproduce()).decode())
