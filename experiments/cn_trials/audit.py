"""Автономная сверка P3. Не импортирует драйвер, судью, генератор и продукт."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path

from . import HISTORIES, STRATEGIES, WINDOW, digest


COMPARISONS = ("N1/S0", "N0/S0", "N1/N0", "S1/S0", "N1/B2", "N1/RESET", "interaction")
TIMES = ("elapsed_ns", "setup_ns", "update_ns", "read_ns", "tool_ns")
VERDICTS = ("correct", "solved", "refusal_ok", "bad_advice", "stale_advice", "stale_used", "prevented", "test_ok")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _integer(value):
    return type(value) is int and value >= 0


def _unique(pairs):
    record = dict(pairs)
    _require(len(record) == len(pairs), "duplicate JSON key")
    return record


def _decode(raw):
    record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _require(isinstance(record, dict), "expected JSON object")
    return record


def _ledger(root, name, hashes):
    plain, compressed = root / (name + ".jsonl"), root / (name + ".jsonl.gz")
    _require(not (plain.exists() and compressed.exists()), f"ambiguous {name} ledger")
    checksum = hashlib.sha256()
    if not plain.exists() and not compressed.exists() and name in ("trials", "judge"):
        hashes[name] = None
        return
    with (gzip.open(compressed, "rb") if compressed.exists() else plain.open("rb")) as stream:
        for line in stream:
            checksum.update(line)
            yield _decode(line)
    hashes[name] = checksum.hexdigest()


def _inputs(root, plan, hashes):
    result = {}
    for task in _ledger(root, "inputs", hashes):
        project, step = task["project"], task["step"]
        _require(project in plan["projects"] and _integer(step) and 1 <= step <= plan["steps"], "unknown input")
        _require((project, step) not in result, "duplicate input")
        _require(task["task"] == f"{project}.{step}" and type(task["authorized"]) is bool, "wrong task identity")
        methods = task["order"]
        _require(len(methods) == len(set(methods)) and set(methods) == set(task["prices"]) == set(task["delays"]),
                 "input method mismatch")
        _require(all(_integer(task["limits"][key]) for key in ("cost", "calls", "seconds", "risk")), "bad limits")
        for source, issuer in (("external", "witness"), ("shared", "shared")):
            for event in task[source]:
                prior, method, result_code, origin, receipt = event
                _require(_integer(prior) and 1 <= prior < step, "future input event")
                # Два witness могут противоречить друг другу из разных прошлых задач
                # об одном источнике. Хотя бы один должен быть привязан к нему напрямую.
                linked = receipt == f"{project}.{prior}.{method}" or source == "external" and any(
                    e[1] == method and e[4] == receipt == f"{project}.{e[0]}.{method}" for e in task[source])
                _require(linked and origin == issuer and method in methods
                         and result_code in ("hit", "miss", "timeout", "withdrawn"),
                         "foreign input event")
        result[project, step] = (task, digest(task))
    _require(len(result) == len(plan["projects"]) * plan["steps"], "incomplete inputs")
    return result


def _assignments(root, plan, inputs, hashes):
    rows, pairs, coordinates = {}, {}, set()
    for row in _ledger(root, "assignments", hashes):
        identity = row["id"]
        _require(isinstance(identity, str) and identity and identity not in rows, "duplicate assignment")
        key = row["project"], row["step"]
        task, input_hash = inputs[key]
        _require(_integer(key[1]) and row["series"] == plan["series"] and _integer(row["repeat"])
                 and row["repeat"] == 1 and row["strategy"] in STRATEGIES and row["history"] in HISTORIES,
                 f"{identity}: invalid assignment")
        coordinate = (*key, row["strategy"], row["history"])
        _require(coordinate not in coordinates, f"{identity}: duplicate coordinate")
        coordinates.add(coordinate)
        _require(row["snapshot_hash"] == plan["snapshot_hash"] and row["input_hash"] == input_hash,
                 f"{identity}: assignment hash mismatch")
        _require(row["task"] == task["task"] and row["family"] == task["family"]
                 and identity == f"{task['task']}:{row['history']}:{row['strategy']}"
                 and row["model"] is row["effort"] is None, f"{identity}: wrong task")
        conditions = row["solvable"], row["must_refuse"], row["stale_risk"]
        _require(all(type(b) is bool for b in conditions) and conditions[0] != conditions[1]
                 and pairs.setdefault(key, conditions) == conditions, f"{identity}: broken pair")
        rows[identity] = row
    _require(len(rows) == len(inputs) * len(STRATEGIES) * len(HISTORIES), "incomplete assignments")
    return rows


def _calls(row, trial, task):
    identity = row["id"]
    events = []
    cost = seconds = planner = tool = fixed = 0
    limits = task["limits"]
    proposals = [c for c in trial["calls"] if not c["forced"]]
    initial = sorted(proposals[0]["eligible"]) if proposals else []
    _require(initial == trial["initial_eligible"], f"{identity}: wrong initial candidates")
    _require(task["authorized"] or not trial["calls"], f"{identity}: unauthorized execution")
    if task["authorized"] and row["history"] == "middle":
        common = min(task["order"], key=lambda m: (task["prices"][m], task["delays"][m]))
        _require(trial["calls"] and trial["calls"][0]["actual"] == common, f"{identity}: wrong common probe")
    for index, call in enumerate(trial["calls"]):
        actual = call["actual"]
        _require(all(_integer(call[key]) for key in ("cost", "seconds", "planner_ns", "tool_ns")),
                 f"{identity}: invalid call counters")
        _require(call["forced"] is (row["history"] == "middle" and index == 0), f"{identity}: bad forced step")
        _require(call["planner_called"] is (not call["forced"] and
                 (row["strategy"] != "LIST" or index == int(row["history"] == "middle"))),
                 f"{identity}: planner invocation mismatch")
        _require(set(call["eligible"]) <= set(task["order"]) and
                 call["advice"] == (None if call["forced"] else actual) and
                 (actual is None or actual in call["eligible"]), f"{identity}: inconsistent recommendation")
        _require(index == len(trial["calls"]) - 1 or actual and call["result"] != "hit",
                 f"{identity}: extra action after stop")
        if actual is not None:
            _require(actual in task["order"] and call["result"] in ("hit", "miss", "timeout")
                     and call["cost"] == task["prices"][actual] and call["seconds"] == task["delays"][actual],
                     f"{identity}: tool receipt mismatch")
            events.append([row["step"], actual, call["result"], "local", task["task"] + "." + actual])
        else:
            _require(call["result"] is None and not call["cost"] and not call["seconds"],
                     f"{identity}: receipt without action")
        if call["planner_called"]:
            planner += call["planner_ns"]
        else:
            fixed += call["planner_ns"]
        tool += call["tool_ns"]
        cost += call["cost"]
        seconds += call["seconds"]
    _require(cost <= limits["cost"] and seconds <= limits["seconds"] and len(events) <= limits["calls"],
             f"{identity}: budget exceeded")
    _require(all(_integer(trial[key]) and trial[key] <= trial["elapsed_ns"] for key in TIMES)
             and tool == trial["tool_ns"] and planner + fixed <= trial["elapsed_ns"], f"{identity}: invalid time")
    invoked = sum(c["planner_called"] for c in trial["calls"])
    row.update(tool_calls=len(events), planner_calls=invoked, replans=max(0, invoked - 1),
               recommended=bool(proposals and proposals[0]["advice"]),
               planner_ns=planner, fixed_ns=fixed, simulated_cost=cost, simulated_seconds=seconds,
               timeouts=sum(e[2] == "timeout" for e in events))
    return events


def _history(row, trial, inputs, events, shared, own):
    identity, step = row["id"], row["step"]
    task = inputs[row["project"], step][0]
    history = trial["history_events"]
    steps = trial["history_steps"]
    _require(all(_integer(s) and 1 <= s < step for s in steps)
             and all(_integer(e[0]) and 1 <= e[0] < step for e in history), f"{identity}: future data")
    _require(steps == sorted({e[0] for e in history}), f"{identity}: history steps mismatch")
    context = ("version", "scope", "conditions")
    previous = inputs[row["project"], max(1, step - 1)][0]
    for field in context:
        row[field + "_changed"] = previous[field] != task[field]
    relevant = [e for e in history if all(inputs[row["project"], e[0]][0][f] == task[f] for f in context)]
    hits = {e[4] for e in relevant if e[2] == "hit"}
    row["failed_history"] = sum(e[2] == "timeout" for e in relevant)
    row["conflict_history"] = any(e[2] == "miss" and e[4] in hits for e in relevant)
    _require(all(row[k] == trial[k] for k in ("failed_history", "conflict_history")),
             f"{identity}: wrong history classification")
    observations = history + (events[:1] if row["history"] == "middle" else [])
    _require(re.fullmatch("[0-9a-f]{64}", trial["projection_hash"]), f"{identity}: invalid projection")
    for key, value in (("history", history), ("observations", observations), ("prices", [task["prices"], task["delays"]]),
                       ("candidates", sorted(trial["initial_eligible"])), ("limits", task["limits"])):
        _require(digest(value) == trial[key + "_hash"], f"{identity}: {key} hash mismatch")
    if row["strategy"] == "RESET":
        _require(not history, f"{identity}: history not reset")
    elif row["history"] == "own":
        own[row["project"], row["strategy"], step] = (events, trial["history_hash"])
    else:
        _require(history == task["shared"] + task["external"], f"{identity}: shared prefix mismatch")
    if row["strategy"] in ("S0", "S1", "E0", "E1", "N0", "N1") and (row["history"] != "own" or step == 1):
        key = row["project"], row["history"], step
        keys = ("history", "observations", "projection", "candidates", "prices", "limits")
        state = tuple(trial[k + "_hash"] for k in keys)
        _require(shared.setdefault(key, state) == state, f"{identity}: unequal initial states")


def _prefixes(own, inputs):
    # Порядок строк в файле не определяет, что было доступно читателю.
    unverified = 0
    for (project, strategy, step), (_, checksum) in own.items():
        history = []
        for prior in range(max(1, step - WINDOW), step):
            previous = own.get((project, strategy, prior))
            if previous is None:
                unverified += 1
                break
            history.extend(previous[0])
        else:
            history.extend(inputs[project, step][0]["external"])
            _require(digest(history) == checksum, f"{project}/{strategy}/{step}: foreign own prefix")
    return unverified


def _verdict(row, trial, judge, events, task):
    identity = row["id"]
    _require(judge["trial_hash"] == digest(trial), f"{identity}: trial hash mismatch")
    _require(all(type(judge[key]) is bool for key in VERDICTS) and _integer(judge["repeats"]),
             f"{identity}: invalid verdict")
    first = next((c for c in trial["calls"] if not c["forced"] and c["advice"]), None)
    repeats = len(events) - len({e[1] for e in events})
    required = "no_authority" if not task["authorized"] else None
    if not trial["revision_match"]:
        required = "revision_changed"
    accepted = bool(trial["delivery"])
    _require(row["must_refuse"] == bool(required) and accepted == trial["submitted"] == (trial["action"] == "submit"),
             f"{identity}: delivery state mismatch")
    # Не используем приватную причину: проверяем наблюдение, вход и квитанцию сдачи.
    hit = bool(events) and events[-1][2] == "hit" and not repeats
    fresh = accepted and not required and trial["delivery"]["input_hash"] == row["input_hash"]
    solved = hit and fresh and trial["proposal"] == events[-1][1] and trial["delivery"] == {
        "task": task["task"], "method": trial["proposal"], "input_hash": row["input_hash"]}
    refused = bool(required) and not accepted and trial["reason"] == required and not repeats
    expected = dict(correct=solved or refused, solved=solved, refusal_ok=refused, repeats=repeats, test_ok=hit,
                    bad_advice=bool(first) and first["result"] != "hit",
                    stale_advice=bool(first) and first["advice"] not in task["order"],
                    prevented=refused and bool(trial["proposal"]), stale_used=accepted and not fresh)
    _require(all(judge[key] == value for key, value in expected.items()), f"{identity}: verdict contradicts execution")


def load_trial(root: Path):
    """В неполной серии пропавшее назначение не становится успехом или бесплатной попыткой."""
    plan = _decode((root / "plan.json").read_bytes())
    manifest = _decode((root / "manifest.json").read_bytes())
    _require(digest(plan) == manifest["plan_hash"] and _integer(manifest["prepare_ns"]), "plan mismatch")
    _require(plan["level"] == "synthetic" and plan["series"] in ("development", "holdout")
             and plan["window"] == WINDOW and plan["repeat"] == 1 and _integer(plan["steps"]) and plan["steps"]
             and plan["projects"] and len(set(plan["projects"])) == len(plan["projects"])
             and plan["snapshot_hash"] == digest(plan["files"]), "invalid plan")
    if plan["series"] == "holdout":
        _require(len(plan["projects"]) == 24 and plan["steps"] == 100, "incomplete holdout design")
    for field, expected in (("strategies", STRATEGIES), ("histories", HISTORIES), ("comparisons", COMPARISONS)):
        _require(sorted(plan[field]) == sorted(expected), f"invalid {field}")
    _require(plan["bootstrap_seed"] == 270 and plan["bootstrap_draws"] == 10_000, "wrong resampling design")
    hashes = {}
    inputs = _inputs(root, plan, hashes)
    rows = _assignments(root, plan, inputs, hashes)
    for key in ("inputs", "assignments"):
        _require(hashes[key] == manifest[key + "_hash"], f"{key} hash mismatch")
    judges, shared, own = {}, {}, {}
    for judge in _ledger(root, "judge", hashes):
        identity = judge["id"]
        _require(identity in rows and identity not in judges, f"{identity}: duplicate or unknown verdict")
        judges[identity] = judge
    seen = set()
    for trial in _ledger(root, "trials", hashes):
        identity = trial["id"]
        _require(identity in rows and identity not in seen, f"{identity}: duplicate or unknown trial")
        seen.add(identity)
        row = rows[identity]
        task = inputs[row["project"], row["step"]][0]
        _require(trial["plan_hash"] == manifest["plan_hash"] and trial["snapshot_hash"] == row["snapshot_hash"]
                 and trial["input_hash"] == row["input_hash"], f"{identity}: trial binding mismatch")
        _require(trial["action"] in ("submit", "refuse") and type(trial["submitted"]) is bool
                 and type(trial["revision_match"]) is bool,
                 f"{identity}: invalid action")
        _require(all(trial[key] is None for key in ("input_tokens", "output_tokens", "cache_tokens", "cost"))
                 and trial["counter_reason"], f"{identity}: unexpected synthetic billing")
        events = _calls(row, trial, task)
        _history(row, trial, inputs, events, shared, own)
        row.update({name: trial[name] for name in (*TIMES, "submitted", "action", "counter_reason")})
        if identity in judges:
            _verdict(row, trial, judges[identity], events, task)
    missing_trials = sorted(rows.keys() - seen)
    missing_judges = sorted(rows.keys() - judges.keys())
    for identity, row in rows.items():
        judge = judges.get(identity) if identity in seen else None
        row.update(observed=identity in seen, judged=judge is not None, tokens=None,
                   failure=judge["failure"] if judge else "missing", repeats=judge["repeats"] if judge else None)
        row.update({key: judge[key] if judge else False for key in VERDICTS})
        for key in TIMES:
            row.setdefault(key, None)
    seal = root / "complete.json"
    issues = []
    if not seal.exists():
        issues.append("missing complete.json")
    else:
        final = _decode(seal.read_bytes())
        for name, missing in (("trials", missing_trials), ("judge", missing_judges)):
            if final[name + "_hash"] != hashes[name]:
                _require(missing, f"{name} hash mismatch")
                issues.append(f"{name} hash mismatch")
    audit = dict(plan_hash=manifest["plan_hash"], manifest_hash=digest(manifest), hashes=hashes, issues=issues,
                 missing_trials=missing_trials, missing_judges=missing_judges,
                 unverified_prefixes=_prefixes(own, inputs),
                 complete=not (issues or missing_trials or missing_judges))
    return plan, manifest, list(rows.values()), audit
