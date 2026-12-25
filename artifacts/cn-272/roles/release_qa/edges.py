"""Контроли границ. Только распакованная сборка, журнал и публичный Python-планировщик."""
import json
from pathlib import Path
import sys

wheel, kit, source = map(Path, sys.argv[1:])
sys.path[:0] = [str(wheel), str(kit / "tools")]
import continuum_next as cn
from continuum_next.ledger import Ledger, canonical
from continuum_next.planning import recommend
from check_272 import TARGET, evidence, reading, plan

assert Path(cn.__file__).resolve().is_relative_to(wheel)
assert cn.__version__ == "2.7.2"
assert (wheel / "continuum_next/planning_history.py").read_bytes() == (
    source / "continuum_next/planning_history.py").read_bytes()
STAGE = dict(TARGET, conditions="stage")
OLD = dict(TARGET, version="v1")
MAPPING = dict(workspace="lab", task_id="current", scope="service", **TARGET,
               bindings=[dict(task_id=task, experiment="scan.b", method="read.b", hit=["yes"], miss=["no"])
                         for task in ("current", "past")])


def build(task, rows, *, complete=False):
    ledger = Ledger()
    claims = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
    plans = [plan("scan.a", TARGET, 1), plan("scan.b", TARGET), plan("outside", OLD)]
    ledger.publish(claims + plans, "tester", 2)
    for rev, row in enumerate(rows, 3):
        ledger.publish(row, "tester", rev)
    packet = ledger.packet(dict(workspace="lab", id=task, version="v2", complete_basis=complete,
                                head="qa", revision=2 + len(rows)))
    if complete:
        for obs in packet["evidence"]:
            obs["measured"] = {"version": obs["version"]}
    return packet


def cases(hit):
    stage = evidence(4, not hit, STAGE)
    old = evidence(4, not hit, OLD)
    same = evidence(4, not hit, TARGET)
    missing = evidence(4, not hit, dict(OLD, conditions=None))
    inherited = evidence(4, not hit, dict(STAGE, version=None))
    local = evidence(5, not hit, TARGET)
    unbound = reading(4, not hit, OLD, "outside")
    withdrawn = lambda key: dict(kind="withdraw", target=key, reason="withdrawn")
    check = dict(kind="verification", target="sample4", verdict="checked", conditions="stage",
                 reason="review", version="meter1")
    same_attempt = reading(4, not hit, TARGET, "scan.b")[1]
    tests = [
        ("local_extra", [stage, local], False),
        ("mixed", [stage, dict(old, id="sample5")], True),
        ("old_no_env", [missing], False),
        ("unknown_stage", [dict(stage, project_version="git:unresolved")], False),
        ("unknown_old", [old, dict(local, project_version="git:unresolved")], False),
        ("inherited_stage", [inherited], True),
        ("checked_stage", [missing, check], True),
        ("unbound_consistent", unbound, True),
        ("unbound_ambiguous", [same, unbound[1]], False),
        ("linked_conflict", [old, same_attempt], False),
        ("ambiguous_issued_check", [missing, same_attempt, check], False),
        ("withdrawal_attempt", [same, same_attempt, withdrawn("trial4")], False),
        ("withdrawal_fact", [same, same_attempt, withdrawn("sample4")], True),
        ("withdrawal_ambiguous_attempt", [old, same_attempt, withdrawn("trial4")], True),
        ("withdrawal_does_not_clear_local", [stage, local, withdrawn("sample4")], False),
        ("measurement_id_not_project", [dict(same, version="v1")], False),
        ("identical_meter_id_and_source", [dict(stage, source="source3")], True),
        ("complete_old", [old], False),
        ("complete_stage", [stage], True),
        ("old_reconfirmed", [old, dict(check, conditions="bench")], False),
        ("rule_no_inheritance", [inherited], False),
        ("ambiguous_claim_origin", [stage], False),
        ("binding", [stage], False),
        ("watch", [stage], False),
        ("contradictory_meter", [stage], False),
        ("contradictory_env", [stage], False),
        ("contradictory_source", [stage], False),
        ("source_metadata_missing", [old], False),
    ]
    for name, items, separate in tests:
        for reverse in (True, False):
            events = [reading(3, hit, TARGET, "scan.b"), items]
            donor = build("past", events[::-1] if reverse else events,
                          complete=name in ("complete_old", "complete_stage", "old_reconfirmed"))
            obs = next(e for e in donor["evidence"] if e["id"] == "sample4")
            if name == "rule_no_inheritance":
                donor["task"]["rule"] = {}
            if name == "ambiguous_claim_origin":
                donor["claims"][1]["origin_unresolved"] = True
            if name == "binding":
                obs["binding_conflict"] = True
            if name == "watch":
                obs["watch_issue"] = "unavailable"
            if name == "contradictory_meter":
                obs["verification"] = dict(check, version="other")
            if name == "contradictory_source":
                obs["verification"] = dict(check, source="other")
            if name == "contradictory_env":
                obs["verification"] = dict(check, conditions="bench")
            if name == "source_metadata_missing":
                del obs["version"]
            yield name, reverse, donor, separate


def run():
    current = build("current", [])
    controls, mismatches = [], []
    for hit in (True, False):
        for name, reverse, donor, separate in cases(hit):
            initial = canonical([current, donor])
            for goal in ("note_rank", "score", "one_probe"):
                result = recommend(current, **TARGET, history=[donor], policy=MAPPING, objective=goal,
                                   compare_history=True)
                attempt, = [r for r in result["observations"] if r["attempt"] == "trial3"]
                assigned = {r["id"]: r["estimate"] for r in result["ranked"]}
                actual = [result["recommended"], result["reason"], attempt["used"], attempt["reason"],
                          assigned.get("scan.b"), result["history_effect"]["without_attempts"]]
                expected = ([("scan.b" if goal == "note_rank" and hit else "scan.a"), "ranked", True,
                             "counted", "2/3" if hit else "1/3", "scan.a"] if separate else
                            [None, "conflicting_evidence", False, "conflicting_evidence", None, "scan.a"])
                if name == "ambiguous_claim_origin":
                    # Относится сразу к обоим знакам. Не годится уже сама целевая попытка.
                    expected = ["scan.a", "ranked", False, "origin_unresolved", "1/2", "scan.a"]
                row = dict(name=name, reverse=reverse, hit=hit, objective=goal, actual=actual, expected=expected)
                controls.append(row)
                if actual != expected:
                    mismatches.append(row)
                assert canonical([current, donor]) == initial
    print(json.dumps({"count": len(controls), "mismatches": mismatches, "controls": controls}))
    assert not mismatches, mismatches[:1]


if __name__ == "__main__":
    run()
