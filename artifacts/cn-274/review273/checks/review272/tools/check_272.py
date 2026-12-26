#!/usr/bin/env python3
"""Приёмка переноса 2.7.2. Только стандартная библиотека, временные SQLite и публичный Store."""
from __future__ import annotations

import argparse
from contextlib import closing, redirect_stdout
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

TARGET = {"version": "v2", "conditions": "bench"}
CONFLICT = "conflicting_evidence"
OBJECTIVES = ("note_rank", "score", "one_probe")
VERSIONS = {"before": "2.7.1", "after": "2.7.2"}
# variation — атрибуты свидетельства противоположного знака в задаче-доноре.
# separate=True требует явного отличия среза. У неизвестного среза такое право отсутствует.
CASES = {
    "other_env": dict(conditions="stage", separate=True),
    "other_version": dict(version="v1", separate=True),
    "both_different": dict(version="v1", conditions="stage", separate=True),
    "reverse_order": dict(conditions="stage", reverse=True, separate=True),
    "standalone_env": dict(conditions="stage", paired=False, separate=True),
    "standalone_version": dict(version="v1", paired=False, separate=True),
    "target_miss": dict(version="v1", positive=False, separate=True),
    "same": {},
    "same_standalone": dict(paired=False),
    "different_meter_same_target": dict(meter="meter-other", paired=False),
    "conditions_missing": dict(conditions=None, paired=False),
    "inherited_task_version": dict(version=None, paired=False),
    "unresolved_project_version": dict(version="git:unresolved", paired=False),
    "mixed_counterevidence": dict(conditions="stage", extra=True),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(path):
    with closing(sqlite3.connect(path)) as conn:
        return sha256("\n".join(conn.iterdump()).encode()).digest()


def plan(name, target, cost=2):
    a, b = ("a", "b") if name != "scan.a" else ("b", "a")
    return dict(kind="experiment", id=name, text=name, cost=cost, seconds=1, risk=0,
                hypotheses=["a", "b"], outcomes=[dict(id="yes", excludes=[a]), dict(id="no", excludes=[b])],
                **target)


def evidence(number, positive, target, meter="meter1"):
    proof = dict(kind="evidence", id=f"sample{number}", text="B", claim="b", source=f"source{number}",
                 stance="supports" if positive else "contradicts", version=meter)
    if target["version"] is not None:
        proof["project_version"] = target["version"]
    if target["conditions"] is not None:
        proof["conditions"] = target["conditions"]
    return proof


def reading(number, positive, target, experiment, meter="meter1"):
    proof = evidence(number, positive, target, meter)
    trial = dict(kind="attempt", id=f"trial{number}", text="B", experiment=experiment,
                 source=proof["source"], status="observed", hypotheses=["a", "b"], cost=2, seconds=1,
                 evidence_id=proof["id"], result="read", outcome="yes" if positive else "no",
                 retry_when="next", **target)
    return [proof, trial]


def start(db, name, second=None):
    task = db.create_task(name, "Locate fault", "Measure", version=TARGET["version"],
                          required_conclusions=["b"])["id"]
    db.claim_task(task, expected_revision=1)
    rows = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
    rows.extend([plan("scan.a", TARGET, 1), plan("scan.b", TARGET)])
    if second:
        rows.append(plan("old.b", second))
    db.checkpoint_task(task, "Measure", "Plans", expected_revision=2, release=False, entries=rows)
    return task


def reject_finish(db, task, revision):
    from continuum_next import ConflictError
    start_state = snapshot(db.path)
    require(not db.select(task, ["b"], strict=True, **TARGET)["included"], "unverified conclusion selected")
    try:
        db.finish_task(task, "Done", expected_revision=revision, conclusions=["b"], strict=True, **TARGET)
    except ConflictError:
        require(snapshot(db.path) == start_state, "rejected finish changed the profile")
        return
    raise ValueError("unverified conclusion accepted")


def compact(answer):
    return dict(recommended=answer["recommended"], reason=answer["reason"],
                estimates={r["id"]: r["estimate"] for r in answer["ranked"]},
                observations={r["attempt"]: [r["reason"], r["used"]] for r in answer["observations"]})


def expect(answer, goal, *, blocked, positive, skip=None):
    require(answer["verified"] is False, "advice must not certify delivery")
    require(answer["remaining_hypotheses"] == ["a", "b"] and not answer["excluded_hypotheses"],
            "history changed current hypotheses")
    obs = {r["attempt"]: r for r in answer["observations"]}
    expected_keys = {"trial3"} | ({"trial4"} if skip else set())
    require(len(answer["observations"]) == len(obs) and obs.keys() == expected_keys, "lost or extra observations")
    if skip:
        require(obs["trial4"]["used"] is False and obs["trial4"]["reason"] == skip,
                "incorrect classification of opposite reading")
    main = obs["trial3"]
    if blocked:
        require(answer["recommended"] is None and answer["reason"] == CONFLICT
                and not answer["ranked"] and main["reason"] == CONFLICT and main["used"] is False,
                f"{goal}: expected {CONFLICT}")
        return
    wanted = "scan.b" if positive and goal == "note_rank" else "scan.a"
    require(answer["recommended"] == wanted and answer["reason"] == "ranked", f"{goal}: expected {wanted}")
    require(main["used"] is True and main["reason"] == "counted"
            and main["vote"] == ("hit" if positive else "miss"), "missing applicable vote")
    stats = {r["id"]: (r["hits"], r["sources"], r["estimate"]) for r in answer["ranked"]}
    require(stats == {"scan.a": (0, 0, "1/2"), "scan.b": (int(positive), 1, "2/3" if positive else "1/3")},
            f"{goal}: wrong counts")
    comparison = answer["history_effect"]
    require(comparison["without_attempts"] == "scan.a" and comparison["choice_changed"] == (wanted == "scan.b")
            and not comparison["excluded_by_attempts"] and not comparison["skipped_as_repeat"],
            "invalid history comparison")


def probe(db, report, stage, *, conditions="bench", version="v2", paired=True, positive=True,
          meter="meter1", reverse=False, extra=False, separate=False):
    secondary = dict(version=version, conditions=conditions)
    current, old = start(db, "current"), start(db, "previous", secondary if paired else None)
    pairs = [(current, "scan.b"), (old, "scan.b")]
    if paired:
        pairs.append((old, "old.b"))
    policy = dict(workspace="lab", task_id=current, scope="service", **TARGET, bindings=[
        dict(task_id=task, experiment=key, method="read.b", hit=["yes"], miss=["no"]) for task, key in pairs])

    def ask(goal="note_rank", **kw):
        return db.recommend(current, policy=policy, objective=goal, compare_history=True, **TARGET, **kw)

    def write(rev, entries):
        db.checkpoint_task(old, "Next", "Reading", expected_revision=rev, release=False, entries=entries)

    good = reading(3, positive, TARGET, "scan.b")
    other = (reading(4, not positive, secondary, "old.b", meter) if paired
             else [evidence(4, not positive, secondary, meter)])
    if extra:
        other.append(evidence(5, not positive, TARGET))
    write(3, other if reverse else good)
    initial = ask()
    if not reverse:
        expect(initial, "note_rank", blocked=False, positive=positive)
    write(4, good if reverse else other)
    frozen = snapshot(db.path)
    try:
        ask(snapshot=initial["snapshot"])
    except ValueError as exc:
        require("snapshot" in str(exc), "unexpected error on historical change")
    else:
        raise ValueError("accepted stale snapshot")
    old_claim = next(c for c in db.handoff(old)["claims"] if c["id"] == "b")
    require(old_claim["state"] == "contested" and old_claim["support_sources"] > 0
            and old_claim["counter_sources"] > 0, "global claim changed")
    skip = None
    if paired:
        skip = "version_changed" if version != TARGET["version"] else (
            "conditions_changed" if conditions != TARGET["conditions"] else CONFLICT)
    blocked = stage == "before" or not separate
    report["expected"] = CONFLICT if blocked else ("hit" if positive else "miss")
    for goal in OBJECTIVES:
        answer = ask(goal)
        if goal == "note_rank":
            report["actual"] = compact(answer)
        expect(answer, goal, blocked=blocked, positive=positive, skip=skip)
    local = db.recommend(old, objective="note_rank", **TARGET)
    report["local"] = compact(local)
    require(local["recommended"] is None and local["reason"] == "review_attempt_source", "weakened local conflict")
    plain = db.recommend(current, objective="note_rank", **TARGET)
    require(plain["recommended"] == "scan.a" and not plain["observations"], "history without policy")
    require(snapshot(db.path) == frozen, "reading mutated the database")
    reject_finish(db, old, 5)
    reject_finish(db, current, 3)
    report["delivery_rejected"] = True
    if not extra:
        withdraw = [dict(kind="withdraw", target="sample4", reason="retracted")]
        if paired:
            withdraw.insert(0, dict(kind="withdraw", target="trial4", reason="retracted"))
        write(5, withdraw)
        expect(ask(), "note_rank", blocked=False, positive=positive, skip="attempt_withdrawn" if paired else None)
        report["withdrawal_ok"] = True
    db.checkpoint_task(current, "Finish", "Local measurement", expected_revision=3, release=False,
                       entries=reading(9, True, TARGET, "scan.b"))
    done = db.finish_task(current, "Done", expected_revision=4, conclusions=["b"], strict=True, **TARGET)
    require(done["completion"] == "verified", "fresh local evidence did not permit delivery")
    db.audit()
    report["local_delivery"] = done["completion"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--stage", choices=list(VERSIONS), required=True)
    args = parser.parse_args()
    version = VERSIONS[args.stage]
    report = dict(stage=args.stage, expected_version=version, version=None, cases={}, errors=[], ok=False)
    status = 2
    try:
        with redirect_stdout(sys.stderr):
            sys.dont_write_bytecode = True
            root = args.repo.resolve(strict=True)
            require((root / "continuum_next/__init__.py").is_file(), "missing continuum_next package")
            sys.path.insert(0, str(root))
            import continuum_next
            require(Path(continuum_next.__file__).resolve() == root / "continuum_next/__init__.py", "wrong import")
            report["version"] = continuum_next.__version__
            if report["version"] != version:
                report["errors"].append("version mismatch")
            for name, options in CASES.items():
                case = report["cases"][name] = dict(ok=False)
                try:
                    with TemporaryDirectory(prefix="cn272-") as work:
                        db = continuum_next.Store(Path(work) / "probe.db", actor="reviewer", strict=True)
                        probe(db, case, args.stage, **options)
                        case["ok"] = True
                except Exception as exc:
                    report["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
        report["ok"] = not report["errors"]
        status = int(not report["ok"])
    except Exception as exc:
        report["errors"].append(f"setup: {type(exc).__name__}: {exc}")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
