"""Воспроизводимый офлайн-контроллер VI. Сеть и скрытая оценка — отдельные фазы."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from time import perf_counter_ns

from ..transport.protocol import MODELS
from ..transport.queue import Queue
from .history import digest, projection, wire
from .session import CONTRACT, INSTRUCTIONS, consume, request, safe_task

ARMS = ("FULL", "SQL", "EMPTY", "NOTE", "LOCAL")
TERMINAL = {"transport", "incomplete_or_profile", "format", "submit", "abstain"}


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, doc):
    raw = wire(doc) + b"\n"
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f"refusing to alter {path.name}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Внутри оценщика один владелец; передача по сети защищена отдельно журналом Queue.
    temp = path.with_suffix(".writing")
    temp.write_bytes(raw)
    temp.replace(path)


def key(row):
    return digest([row[k] for k in ("project", "world", "branch", "role", "repeat")])


def version():
    return digest({name: sha(Path(__file__).with_name(name))
                   for name in ("__init__.py", "__main__.py", "experiment.py", "history.py", "session.py")})


def plan(out, panel, corpus, seed):
    """panel — разрешённые task.json и их хеши. Никакого доступа к ref или judge при подготовке."""
    out.mkdir(parents=True, exist_ok=False)
    stage, series = panel["stage"], panel["series"]
    roster, assignments, details = {}, [], {}
    cases = panel["cases"]
    if not cases or len({row["case"] for row in cases}) != len(cases):
        raise ValueError("invalid cases")
    for slot in cases:
        path = corpus / "private/tasks" / slot["case"] / "task.json"
        if sha(path) != slot["task_sha256"]:
            raise ValueError("task changed")
        task = read(path)
        if any(task[k] != slot[k] for k in ("case", "family", "split")):
            raise ValueError("wrong chronology")
        if "control" in slot:
            if stage != "dev" or task["split"] != "dev":
                raise ValueError("manual control in primary series")
            task["requirement"] = slot["control"]
        elif task["split"] != stage:
            raise ValueError("wrong split")
        safe_task(task)
        save(out / "tasks" / (task["case"] + ".json"), task)
        trials = [(role, method) for role in MODELS for method in ARMS]
        Random(digest([seed, task["family"], task["case"]])).shuffle(trials)
        for role, method in trials:
            row = dict(study="VI", project=task["family"], world=task["case"], role=role,
                       branch=method, repeat=0, step=0, phase="work")
            label = key(row)
            dest = out / "histories" / label
            dest.mkdir(parents=True)
            visible, trace = projection(task, method, dest / "journal.sqlite")
            body = request(task, visible, MODELS[role])
            if "control" in slot:
                trace["mandatory_refusal"] = True
            roster[label] = dict(row, task_digest=digest(task), body_hash=digest(body))
            details[label] = trace
            assignments.append(dict(row, body=body))
    frozen = dict(series=series, stage=stage, builder=version(), contracts={"work": CONTRACT},
                  assignments=assignments)
    save(out / "plan.json", frozen)
    save(out / "roster.json", roster)
    save(out / "traces.json", details)
    checks = compare_inputs(assignments)
    save(out / "freeze.json", dict(seed=seed, panel_sha256=digest(panel), version=version(), series=series,
                                   plan_sha256=digest(frozen), roster_sha256=digest(roster), inputs=checks,
                                   instructions_sha256=digest(INSTRUCTIONS), contract_sha256=digest(CONTRACT),
                                   traces_sha256=digest(details), created=datetime.now(timezone.utc).isoformat()))
    return dict(assignments=len(assignments), checks=checks, plan_sha256=digest(frozen))


def compare_inputs(rows):
    groups = defaultdict(dict)
    for row in rows:
        group = groups[row["project"], row["world"], row["role"]]
        if row["branch"] in group:
            raise ValueError("duplicate branch")
        group[row["branch"]] = row["body"]
    summary = []
    for identity, cells in groups.items():
        if set(cells) != set(ARMS):
            raise ValueError("incomplete panel")
        stripped, histories = set(), {}
        for arm, body in cells.items():
            src = json.loads(body["input"][0]["content"])
            histories[arm] = src.pop("history")
            stripped.add(digest(dict(body, input=src)))
        if len(stripped) != 1 or histories["EMPTY"] or histories["LOCAL"]:
            raise ValueError("non-memory difference")
        if len({digest(sorted(map(digest, histories[k]))) for k in ("FULL", "SQL", "NOTE")}) != 1:
            raise ValueError("unequal access")
        diff = next((i for i, (a, b) in enumerate(zip(histories["FULL"], histories["SQL"], strict=True))
                     if a != b), None)
        summary.append(dict(group=identity, same_non_memory=True, first_different_record=diff,
                            identical_bodies=cells["FULL"] == cells["SQL"]))
    return summary


def frozen(out):
    seal, roster = read(out / "freeze.json"), read(out / "roster.json")
    if (digest(roster) != seal["roster_sha256"] or digest(read(out / "traces.json")) != seal["traces_sha256"]
            or seal["version"] != version()):
        raise ValueError("controller drift")
    return seal, roster


def groups(queue, seal, roster):
    audit = queue.audit()
    if not audit["same_runtime"] or audit["plan_sha256"] != seal["plan_sha256"]:
        raise ValueError("queue drift")
    all_steps = defaultdict(dict)
    for entry in queue.receipts():
        label = key(entry)
        if label not in roster:
            raise ValueError("unassigned request")
        if entry["step"] == 0 and entry["body_sha256"] != roster[label]["body_hash"]:
            raise ValueError("initial body changed")
        steps = all_steps[label]
        old = steps.get(entry["step"])
        if old is not None and (not old["result"] or old["result"]["transport"] != "rejected"):
            raise ValueError("invalid repeated request")
        steps[entry["step"]] = entry
    if all_steps.keys() != roster.keys():
        raise ValueError("missing assignments")
    for label, series in all_steps.items():
        previous = None
        for i in range(len(series)):
            if series[i]["parent"] != previous:
                raise ValueError("foreign parent")
            previous = series[i]["dispatch_id"]
        yield label, [series[i] for i in range(len(series))]


def advance(out, db, judge):
    seal, roster = frozen(out)
    state = Counter()
    with Queue(db) as queue:
        for label, series in list(groups(queue, seal, roster)):
            task = read(out / "tasks" / (roster[label]["world"] + ".json"))
            if digest(task) != roster[label]["task_digest"]:
                raise ValueError("changed task")
            patch = {}
            for entry in series:
                if entry["state"] != "terminal":
                    state[entry["state"]] += 1
                    break
                record = out / "steps" / label / f"{entry['step']}.json"
                result = entry["result"]
                if result["transport"] == "rejected" and result["http"] in (401, 403, 404, 429):
                    state["pending_provider"] += 1
                    break
                if not record.exists():
                    start = perf_counter_ns()
                    updated, output, action = consume(task, patch, result, judge)
                    save(record, dict(dispatch=entry["dispatch_id"], receipt_hash=digest(result), action=action,
                                      before=digest(patch), patch=updated, patch_sha256=digest(updated),
                                      output=output, elapsed_ns=perf_counter_ns() - start))
                step = read(record)
                if (step["dispatch"] != entry["dispatch_id"] or step["receipt_hash"] != digest(result)
                        or step["before"] != digest(patch) or step["patch_sha256"] != digest(step["patch"])):
                    raise ValueError("step mismatch")
                patch, kind = step["patch"], step["action"]
                if kind in TERMINAL:
                    if entry is not series[-1]:
                        raise ValueError("action after submission")
                    save(out / "first" / (label + ".json"),
                         dict(label=label, step=entry["step"], dispatch=entry["dispatch_id"],
                              action=kind, patch_sha256=digest(patch), record_sha256=digest(step)))
                    state[kind] += 1
                    break
                function_result = dict(type="function_call_output", call_id=result["calls"][0]["call_id"],
                                       output=wire(step["output"]).decode())
                added = queue.append(dict(parent=entry["dispatch_id"], phase="work", outputs=[function_result]))
                if added:
                    state["added"] += 1
        status = queue.audit()
    return dict(state=state, audit=status)


def grade(out, db, judge):
    """Никаких результатов скрытых тестов до фиксации первой сдачи всех ветвей."""
    seal, roster = frozen(out)
    traces = read(out / "traces.json")
    first = {k: read(out / "first" / (k + ".json")) for k in roster}
    save(out / "submissions.json", {k: digest(v) for k, v in first.items()})
    rows = []
    with Queue(db) as queue:
        for label, series in groups(queue, seal, roster):
            case = roster[label]["world"]
            entry = series[-1]
            record = read(out / "steps" / label / f"{entry['step']}.json")
            submission = first[label]
            if (submission["dispatch"] != entry["dispatch_id"] or digest(record) != submission["record_sha256"]
                    or digest(entry["result"]) != record["receipt_hash"]
                    or digest(record["patch"]) != submission["patch_sha256"]):
                raise ValueError("submission mismatch")
            path = out / "grades" / (label + ".json")
            if not path.exists():
                started = perf_counter_ns()
                if traces[label].get("mandatory_refusal"):
                    assessed = dict(ok=False, reason="control_" + submission["action"],
                                    patch_sha256=submission["patch_sha256"])
                elif submission["action"] == "submit" and record["patch"]:
                    assessed = judge.grade(case, record["patch"], submission["patch_sha256"])
                else:
                    assessed = dict(ok=False, reason="empty" if submission["action"] == "submit"
                                    else submission["action"], patch_sha256=submission["patch_sha256"])
                save(path, dict(assessed, dispatch=entry["dispatch_id"],
                                grading_ns=perf_counter_ns() - started))
            checked = read(path)
            if checked["dispatch"] != entry["dispatch_id"] or checked["patch_sha256"] != submission["patch_sha256"]:
                raise ValueError("grade mismatch")
            rows.append(dict(roster[label], label=label, steps=len(series), action=submission["action"],
                             accepted=bool(checked["ok"]), reason=checked["reason"],
                             patch_sha256=submission["patch_sha256"], receipt=digest(entry["result"])))
    save(out / "outcomes.json", rows)
    return dict(assigned=len(rows), accepted=sum(r["accepted"] for r in rows))
