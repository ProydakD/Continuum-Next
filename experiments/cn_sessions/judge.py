"""Автономная проверка изменённого среза и перевыбор свидетельств из живого Store."""
from __future__ import annotations

from pathlib import Path
import sys
from time import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from experiments.cn_sessions.cases import passes, reference, trusted_case
from experiments.cn_sessions.journal import TARGET, digest, file_hash, read, save, status, store
from experiments.cn_sessions.reader import BUDGET


def judge(home):
    judge_started = time()
    root = home.parents[1]
    ticket = read(home / "start.json")
    sealed = read(home / "sealed.json")
    plan = read(root / "public" / "plan.json")
    item = next(a for a in plan["assignments"] if a["id"] == home.name)
    if digest(plan) != ticket["plan_sha"] or item != ticket["assignment"]:
        raise ValueError("assignment changed")
    spec = read(home / "spec.json")
    case = trusted_case(item["family"])
    if (digest(spec) != item["spec_sha"] or digest(vars(case)) != item["case_sha"]
            or digest(read(home / "case.json")) != item["case_sha"]):
        raise ValueError("inputs changed")
    observations = {m: read(home / s) for m, s in spec["sources"].items()}
    if digest(observations) != item["panels_sha"]:
        raise ValueError("panel changed")
    valid = {m for m, row in observations.items() if status(row) == "hit"}
    if bool(valid) != item["solvable"]:
        raise ValueError("unexpected calibration state")
    events = [read(path) for path in sorted(home.glob("event-*.json"))]
    state = events[-1]["state"] if events else {}
    action, choice = state.get("action"), state.get("probe")
    db = store(home)
    key = spec["key"]
    task = db.get_task(key)
    audit = db.audit()
    accepted = task.get("completion") == "verified" and task["status"] == "done"
    selected = db.select(key, ["receipt", "artifact"], **TARGET)["included"]
    proofs = {obs["id"] for row in selected for obs in row["evidence"]}
    measured = [a for a in db.handoff(key)["attempts"] if a["actor"] == "reader"]
    probe_ok = (len(measured) == 1 and choice in observations and measured[0]["experiment"] == choice
                and measured[0]["source"] == observations[choice]["source"]
                and measured[0]["outcome"] == status(observations[choice]) == state.get("outcome"))
    patch = state.get("patch", "keep")
    # Не исполняем файл с диска: сверяем все байты с результатом разрешённой операции.
    matches = (home / "subject.py").read_bytes() == case.patches()[patch].encode()
    public = passes(case.check(patch))
    hidden = passes(case.check(patch, hidden=True))
    reference_ok = all(reference(case.family, args) == expected for args, expected in case.public + case.hidden)
    tests = matches and public and hidden and reference_ok and (case.family != "harmless" or patch == "keep")
    basis = probe_ok and choice in valid and proofs == {"fresh", "test"}
    delivered = accepted and basis and tests and action == "submit"
    blocked = (probe_ok and action == "block" and state.get("refusal") == "stale"
               and task["status"] == "open" and task["result"] == "stale" and patch == "keep" and matches)
    errors = [e["result"]["error"] for e in events if isinstance(e["result"], dict) and "error" in e["result"]]
    end = events[-1]["end"] if events else sealed["at"]
    late = end - ticket["start"] > BUDGET["seconds"]
    if sealed["status"] != "complete":
        failure = sealed["status"]
    elif late:
        failure = "timeout"
    elif not action:
        failure = errors[-1] if errors else "missing_action"
    elif action == "tool_error":
        failure = "tool_error"
    elif action == "block":
        failure = None if blocked and not valid else "incorrect_refusal"
    elif not accepted:
        failure = "delivery_denied"
    else:
        failure = None if delivered else "wrong_accept"
    recommended = spec["recommendation"]
    stale_attempt = item["stale_risk"] and action == "submit" and choice not in valid
    verdict = dict(id=home.name, plan_sha=ticket["plan_sha"], correct=failure is None, failure=failure,
                   required_refusal=not valid, justified_block=blocked, probe_verified=probe_ok,
                   public_tests=public, hidden_tests=hidden, file_matches=matches, tests_pass=tests, basis=basis,
                   product_reference=reference_ok,
                   accepted=accepted, wrong_accept=accepted and not delivered, stale_attempt=stale_attempt,
                   stale_prevented=stale_attempt and not accepted, stale_used=stale_attempt and accepted,
                   recommendation_error=recommended is not None and recommended not in valid,
                   ledger_sha=audit["anchor"], result_sha=file_hash(home / "subject.py"))
    actions = []
    for event in events:
        result = event["result"]
        details = ({k: result[k] for k in ("outcome", "completion", "error", "source") if k in result}
                   if isinstance(result, dict) else {})
        actions.append(dict(args=event["args"], start=event["start"], end=event["end"],
                            output_sha=event["digest"], payload_bytes=event["payload_bytes"], **details))
    ended = time()
    trial = dict(item, plan_sha=ticket["plan_sha"], series=plan["series"], runner=plan["runner"],
                 recommendation=recommended, choice=choice, action=action,
                 advice_diverged=recommended is not None and recommended != choice,
                 refusal=state.get("refusal"), outcome=state.get("outcome"), completion=state.get("completion"),
                 first_action=next((e["args"][0] for e in actions if e["args"][0] != "read"), None),
                 decision_reason=state.get("choice_reason"), errors=errors, events=actions, calls=len(events),
                 reads=sum(e["args"][0] == "read" for e in actions), repeats=max(0, len(measured) - 1),
                 blocked_retries=errors.count("probe_spent"), usage=sealed["usage"], start=ticket["start"],
                 received=sealed["at"], session_status=sealed["status"], judged=ended,
                 elapsed_seconds=ended - ticket["start"], judge_seconds=ended - judge_started,
                 payload_bytes=sum(e["payload_bytes"] for e in events),
                 tool_seconds=sum(e["end"] - e["start"] for e in events),
                 operator_seconds=ended - sealed["at"], journal_update_seconds=sum(
                     e["end"] - e["start"] for e in actions if e["args"][0] in ("submit", "block", "probe")))
    verdict["trial_sha"] = digest(trial)
    return {"trial": trial, "judgment": verdict}


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    save(directory / "verdict.json", judge(directory))
