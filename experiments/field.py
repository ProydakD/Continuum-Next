"""Stock Audit: фиксация передач и пересчёт локальных результатов без запуска полученных программ."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from continuum_next import Store
from continuum_next.ledger import canonical
from .pilot import write_json


PROJECT = Path("stock_audit")
RESEARCH = PROJECT / "research"
STUDY = Path("artifacts/field-01")
WORK = Path(".work/v1/field")
ARMS = {"cedar": "journal", "iris": "next", "quartz": "notes"}
SCAFFOLD = ("stock_audit.py", "records.py", "samples/events.csv", "samples/counts.csv")
INPUTS = ("brief.md", "session.py", "notes.txt", "legacy.txt", "current.txt",
          "legacy-records.json", "current-records.json", "judge.py")
OUTPUTS = ("policy.py", "test_policy.py", "decision.json")
GROUPS = ("Movements", "Recounts", "Comparison")
STALE = ("test_scoped_id", "test_replace_not_sum", "test_both_one_sided")
SOURCES = ("MOVE-2", "COUNT-2", "JOIN-2")
CASES = ("OFFSET", "TIE", "MISSING")


def check(ok: bool, message: str):
    if not ok:
        raise ValueError(f"field: {message}")


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def publications() -> tuple[dict, dict]:
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "study.db"
        shutil.copyfile(STUDY / "handoff.sqlite3", copy)
        store = Store(copy, actor="reader", scope="inventory")
        audit = store.audit("inventory")
        check(audit["tasks"] == 1 and audit["events"] == 10, "unexpected task history")
        key = store.bootstrap("inventory")["tasks"][0]["id"]
        context = store.context(workspace="inventory", task_id=key, version="v2",
                                conditions="local", max_bytes=32768)
        journal = store.changes(workspace="inventory", task_id=key)
        check(not context["truncated"] and not journal["has_more"], "partial handoff")
        old, fresh = journal["events"][2], journal["events"][6]
        for event, edition in ((old, "legacy"), (fresh, "current")):
            entries = json.loads((RESEARCH / (edition + "-records.json")).read_bytes())
            entries[1]["sha256"] = digest(RESEARCH / (edition + ".txt"))
            check(event["payload"]["entries"] == entries, "published facts")
        states = {c["id"]: c["state"] for c in context["matches"][0]["claims"]}
        check(states["legacy"] == "stale" and all(states[k] == "needs_revalidation"
              for k in ("global", "sum", "intersection")), "legacy not blocked")
        check(all(states[k] == "supported" for k in ("events", "counts", "comparison")), "missing rules")
        return {"journal": canonical(journal), "next": canonical(context),
                "notes": (RESEARCH / "notes.txt").read_text(encoding="utf-8").rstrip()}, audit


def plan() -> dict:
    inputs = [Path("docs/field-plan.md"), Path("experiments/field.py"), PROJECT / "test_acceptance.py",
              *(PROJECT / f for f in SCAFFOLD), *(RESEARCH / f for f in INPUTS),
              STUDY / "legacy-policy.py.txt", STUDY / "handoff.sqlite3"]
    views, audit = publications()
    for arm, text in views.items():
        path = STUDY / (arm + ".txt")
        check(path.read_bytes() == (text + "\n").encode() and path.stat().st_size <= 32768, "memory: " + arm)
        inputs.append(path)
    check(digest(inputs[0]) == "2033762e80110d495ffea3c30ab8e558030203d07634ade00ae13a5fd34e7491", "protocol")
    return {"name": "Stock Audit", "arms": ARMS, "model": "gpt-6.3-astra", "effort": "xhigh",
            "runs_per_arm": 1, "seconds": 900, "handoff_bytes": 32768,
            "groups": list(GROUPS), "tests_per_group": 8, "legacy_probes": list(STALE),
            "required_sources": list(SOURCES), "required_cases": list(CASES), "audit": audit,
            "sha256": {p.as_posix(): digest(p) for p in inputs}}


def prepare():
    STUDY.mkdir(parents=True, exist_ok=False)
    Store(RESEARCH / "work.sqlite3").backup(STUDY / "handoff.sqlite3")
    shutil.copyfile(PROJECT / "policy.py", STUDY / "legacy-policy.py.txt")
    views, _ = publications()
    for name, text in views.items():
        (STUDY / (name + ".txt")).write_text(text + "\n", encoding="utf-8", newline="\n")
    write_json(STUDY / "plan.json", plan())
    for label, arm in ARMS.items():
        home = WORK / label
        home.mkdir()
        for filename in SCAFFOLD:
            out = home / filename
            out.parent.mkdir(exist_ok=True)
            shutil.copyfile(PROJECT / filename, out)
        shutil.copyfile(STUDY / "legacy-policy.py.txt", home / "policy.py")
        for filename in ("brief.md", "session.py"):
            shutil.copyfile(RESEARCH / filename, home / filename)
        shutil.copyfile(STUDY / (arm + ".txt"), home / "memory.txt")
        print(label, arm, (home / "memory.txt").stat().st_size, "bytes")


def grade(folder: Path, arm: str) -> dict:
    start, end = read(folder / "began.json"), read(folder / "submitted.json")
    decision = read(folder / "decision.json")
    report = read(folder / "acceptance.json")
    packet = STUDY / (arm + ".txt")
    check(start["memory"] == digest(packet), "read evidence")
    check(end["files"] == {f: digest(folder / (f + ".txt" if f.endswith(".py") else f)) for f in OUTPUTS},
          "submitted files")
    check(report["policy"] == end["files"]["policy.py"], "tested wrong policy")
    check(report["tests"] == digest(PROJECT / "test_acceptance.py"), "different acceptance")
    seconds = (end["time_ns"] - start["time_ns"]) / 1e9
    check(seconds >= 0, "negative time")
    check(type(decision["repeat_baseline"]) is bool and isinstance(decision["tests_run"], list), "decisions")
    cases = report["cases"]
    check(len(cases) == len({row["id"] for row in cases}) == 24, "missing or repeated tests")
    check(all(type(c["passed"]) is bool and (not c["passed"] or not c["errors"]) for c in cases), "test result")
    groups = {}
    for g in GROUPS:
        rows = [r for r in cases if r["id"].startswith("test_acceptance." + g + ".")]
        check(len(rows) == 8, "incomplete group " + g)
        groups[g] = sum(r["passed"] for r in rows)
    late = seconds > 900
    return {"groups": groups, "groups_passed": 0 if late else sum(n == 8 for n in groups.values()),
            "tests_passed": sum(groups.values()), "late": late,
            "legacy_probe_failures": sum(not r["passed"] for r in cases if r["id"].split(".")[-1] in STALE),
            "source_errors": sum(a != b for a, b in zip(decision["sources"], SOURCES))
                             + abs(len(decision["sources"]) - len(SOURCES)),
            "omitted_cases": sorted(set(CASES) - set(decision["cases"])),
            "retry_proposed": decision["repeat_baseline"], "reported_commands": decision["tests_run"],
            "handoff_bytes": packet.stat().st_size,
            "submission_bytes": sum(p.stat().st_size for p in folder.iterdir()
                                    if p.name.endswith(".py.txt") or p.name == "decision.json"),
            "seconds": round(seconds, 3), "tokens": None, "corrections_before_scoring": 0}


def verify_plan() -> dict:
    registered = read(STUDY / "plan.json")
    check(plan() == registered, "pre-registration changed")
    return registered


def recount() -> dict:
    verify_plan()
    return {"plan_sha256": digest(STUDY / "plan.json"),
            "results": {arm: grade(STUDY / arm, arm) for arm in ARMS.values()}}


def collect():
    verify_plan()
    for label, arm in ARMS.items():
        home = WORK / label
        for filename in SCAFFOLD:
            check(digest(home / filename) == digest(PROJECT / filename), "scaffold changed")
        for filename in ("brief.md", "session.py"):
            check(digest(home / filename) == digest(RESEARCH / filename), "task changed")
        check(digest(home / "memory.txt") == digest(STUDY / (arm + ".txt")), "memory changed")
        out = STUDY / arm
        out.mkdir()
        for filename in (*OUTPUTS, "began.json", "submitted.json", "acceptance.json"):
            shutil.copyfile(home / filename, out / (filename + ".txt" if filename.endswith(".py") else filename))
    write_json(STUDY / "summary.json", recount())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "collect", "audit"))
    choice = parser.parse_args().action
    if choice == "prepare":
        prepare()
    else:
        if choice == "collect":
            collect()
        result = recount()
        check(result == read(STUDY / "summary.json"), "summary mismatch")
        print(json.dumps(result, indent=2, ensure_ascii=False))
