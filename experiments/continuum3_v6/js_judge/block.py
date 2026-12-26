"""Не обращаться к скрытым пробам, пока не запечатан весь список первых сдач."""

import json

from .judge import lines, measure
from .sandbox import digest, encode
from .visible import apply_patch


ID = ("project", "case", "arm", "repeat")
FIELDS = {*ID, "snapshot", "patch", "patch_sha256", "status"}


def _rows(raw):
    rows = {}
    for line in raw.split(b"\n")[:-1]:
        row = json.loads(line)
        key = tuple(row[name] for name in ID)
        if (encode(row) != line or key in rows or type(key[-1]) is not int or key[-1] < 0
                or not all(isinstance(s, str) and s for s in key[:3])):
            raise ValueError("noncanonical or duplicate assignment")
        rows[key] = row
    if not raw.endswith(b"\n") or not rows:
        raise ValueError("incomplete block")
    return rows


def verify(block, signature, cases):
    raw = (block / "seal.json").read_bytes()
    if digest(raw) != signature:
        raise ValueError("untrusted seal")
    assignments = (block / "assignments.jsonl").read_bytes()
    submissions = (block / "submissions.jsonl").read_bytes()
    expected = {
        "assignments_sha256": digest(assignments),
        "submissions_sha256": digest(submissions),
        "count": assignments.count(b"\n"),
    }
    if encode(json.loads(raw)) != encode(expected):
        raise ValueError("broken seal")
    assigned, submitted = _rows(assignments), _rows(submissions)
    if assigned.keys() != submitted.keys():
        raise ValueError("missing or extra submission")
    for key, row in submitted.items():
        spec, _ = cases[row["case"]]
        if (set(row) != FIELDS or row["project"] != spec["project"]
                or row["snapshot"] != assigned[key]["snapshot"]
                or row["snapshot"] != spec["snapshot"]
                or row["status"] not in ("no_submission", "submitted")
                or (row["status"] == "no_submission" and row["patch"] != {})
                or row["patch_sha256"] != digest(encode(row["patch"]))):
            raise ValueError("mismatched assignment")
    return list(submitted.values())


def adjudicate(out, submissions, cases, plan, frozen):
    """Только для уже начатой серии. При owner_hold вызывается исключительно verify."""
    verdicts = []
    for row in submissions:
        case = row["case"]
        event = {k: row[k] for k in (*ID, "snapshot", "patch_sha256", "status")}
        event["accepted"] = False
        if row["status"] == "submitted":
            try:
                changed = apply_patch(cases[case][1], row["patch"])
            except ValueError:
                event["status"] = "denied_scope"
            else:
                result = measure(case, changed, plan[case]["tests"], frozen["baseline"][case])
                event.update(accepted=result["accepted"], evidence=result)
        verdicts.append(event)
    lines(out / "verdicts.jsonl", verdicts)
    return {"submitted_or_absent": len(verdicts), "accepted": sum(v["accepted"] for v in verdicts)}
