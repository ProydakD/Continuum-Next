"""Программный читатель видит только размер набора и прошлые замеры своего семейства."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns as clock

from .protocol import (HERE, METHODS, TIMEOUT, digest, encode, files_at, inspect_panel, registered,
                       require, snapshot, versions)

TARGET = dict(version="panel-v1", conditions="local-node24")


def subset(values, method):
    return values[:len(values) // 2] if method == "a" else values[len(values) // 2:]


def measures(method, source, readings, seconds=0):
    signal = "red" if not all(readings) else "green"
    evidence = dict(kind="evidence", id="proof." + method, claim=method + "." + signal,
                    text="Измерение среза", stance="supports", source=source,
                    sha256=digest([source, method, readings]), project_version=TARGET["version"],
                    conditions=TARGET["conditions"])
    trial = dict(kind="attempt", id="trial." + method, experiment=method,
                 hypotheses=[method + ".red", method + ".green"], **TARGET,
                 text="Проверка среза", status="observed", seconds=seconds, cost=len(readings),
                 source=source, result=signal, outcome=signal,
                 evidence_id=evidence["id"], retry_when="Новый вход")
    return [evidence, trial]


def choose(store, family, count, history, strategy):
    """Ни файлов, ни полного результата текущего шага здесь нет."""
    bindings = []

    def publish(size, observations):
        tid = store.create_task("Проверка", "Проверить срез", "Выбрать метод", version=TARGET["version"])["id"]
        store.claim_task(tid, expected_revision=1)
        entries = []
        for method in METHODS:
            red, green = method + ".red", method + ".green"
            entries.extend([
                dict(kind="claim", id=red, text="Есть расхождение", scope=family),
                dict(kind="claim", id=green, text="Нет расхождений", scope=family),
                dict(kind="experiment", id=method, hypotheses=[red, green], text="Срез " + method,
                     **TARGET, seconds=TIMEOUT, risk=0, cost=len(subset(range(size), method)),
                     outcomes=[dict(id="red", excludes=[green]), dict(id="green", excludes=[red])]),
            ])
            bindings.append(dict(task_id=tid, experiment=method, method="partition." + method,
                                 hit=["red"], miss=["green"]))
        store.checkpoint_task(tid, "Выбрать", "Методы", expected_revision=2,
                              entries=entries + observations, release=False)
        return tid

    for source, values in history:
        prior = []
        for method in METHODS:
            prior += measures(method, source, subset(values, method))
        publish(len(values), prior)
    tid = publish(count, [])
    policy = dict(workspace="lab", task_id=tid, scope=family, bindings=bindings, **TARGET)
    start = clock()
    result = store.recommend(tid, **TARGET, policy=policy, max_risk=0, max_cost=(count + 1) // 2,
                             max_seconds=TIMEOUT, objective="score" if strategy == "S0" else "note_rank",
                             direct_confirmation=strategy == "N1")
    elapsed = clock() - start
    require(result["verified"] is False, "advice must not verify")
    require(result["next_offset"] is None and len(result["observations"]) == 2 * len(history)
            and all(row["used"] for row in result["observations"]), "incomplete history projection")
    return tid, result, elapsed


def execute(workspace, files, mode, count):
    """Только доверенные и проверенные оператором входы. Не песочница для чужого кода."""
    workspace.mkdir()
    for name, body in files.items():
        (workspace / name).write_bytes(body)
    env = {k: v for k, v in os.environ.items() if k.lower() in {"systemroot", "path", "windir", "pathext"}}
    try:
        proc = subprocess.run(["node", "--permission", "--allow-fs-read=.", "test.mts", mode],
                              cwd=workspace, capture_output=True, timeout=TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return "timeout", None, ()
    if proc.returncode:
        return "failed", proc.returncode, ()
    try:
        values = json.loads(proc.stdout)
    except (ValueError, UnicodeError):
        values = None
    if not isinstance(values, list) or len(values) != count or not all(type(v) is bool for v in values):
        return "invalid", proc.returncode, ()
    return "observed", 0, tuple(values)


def prefix(history):
    return [dict(snapshot=source, measurement=digest([source, readings])) for source, readings in history]


def trial(job, case, history, workspace, plan_hash):
    from continuum_next import Store

    start = clock()
    store = Store(workspace / "memory.db", actor="pilot")
    tid, result, plan_ns = choose(store, job["family"], job["count"], history, job["strategy"])
    planned = clock()
    candidates = sorted(row["id"] for row in result["ranked"])
    chosen = result["recommended"]
    require(chosen is None or chosen in METHODS and chosen in candidates, "unexpected advice")
    files = files_at(case.folder)
    require(snapshot(files) == job["snapshot"], "snapshot changed after registration")
    files["runner.mjs"] = (HERE / "runner.mjs").read_bytes()
    source = job["snapshot"]
    status, code, observed = "refused", None, ()
    if chosen:
        status, code, observed = execute(workspace / "probe", files, chosen, len(subset(range(job["count"]), chosen)))
    tested = clock()
    if observed:
        store.checkpoint_task(tid, "Проверка приёмкой", "Результат среза", expected_revision=3,
                              entries=measures(chosen, source, observed, (tested - planned + 999999999) // 10**9))
    saved = clock()
    # Другой процесс и каталог; не передаём совет, результат пробы или журнал.
    check, full_code, full = execute(workspace / "judge", files, "all", job["count"])
    end = clock()
    valid = full == case.expected
    slice_ok = bool(observed) and valid and observed == subset(full, chosen)
    agrees = slice_ok and all(observed) == all(full)
    history_ids = prefix(history)
    timing = dict(memory=planned - start - plan_ns, recommend=plan_ns, probe=tested - planned,
                  update=saved - tested, judge=end - saved)
    row = dict(**job, plan=plan_hash, prefix=history_ids, prefix_hash=digest(history_ids),
               candidates=candidates, recommended=chosen, reason=result["reason"], selected=chosen,
               status=status, exit=code, recorded=bool(observed), delivery="not_requested",
               planner_snapshot=result["snapshot"], observed_tests=len(observed), elapsed_ns=end - start,
               timing_ns=timing, bytes_read=sum(map(len, files.values())), processes=1 + int(bool(chosen)),
               store_calls=3 * (len(history) + 1) + 1 + int(bool(observed)), repeats=0,
               input_tokens=None, output_tokens=None, cache_tokens=None, price=None, queue_ns=None)
    judge = dict(id=job["id"], trial=digest(row), plan=plan_hash, snapshot=source,
                 measurement=digest([source, full]) if valid else None, solvable=True, refusal_required=False,
                 stale_risk=False, status=check, exit=full_code, verified=valid, slice_ok=slice_ok,
                 agrees=agrees, missed_defect=slice_ok and not agrees)
    return row, judge, full


def append(path, record):
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(encode(record) + "\n")


def replay(root, out):
    from .scoring import load, recount

    plan, jobs, manifest = registered(out)
    panels, inputs, prep = inspect_panel(root)
    require(plan["versions"] == versions() and plan["panels"] == panels
            and all(plan[k] == v for k, v in prep.items()), "changed environment or inputs")
    rows, judges = load(out, jobs, manifest)
    require(list(rows) == list(judges) == [job["id"] for job in jobs[:len(rows)]], "not a resumable prefix")
    history = []
    for index, job in enumerate(jobs):
        key = job["id"]
        family, step = job["family"], job["step"]
        case = inputs[family][step - 1]
        if not index % 2:
            measured = ()
        if step == 1:
            history = []
        if key not in rows:
            with TemporaryDirectory(dir=root.parent) as temp:
                row, judge, full = trial(job, case, history, Path(temp), manifest["plan"])
            append(out / "trials.jsonl", row)
            append(out / "judges.jsonl", judge)
            rows[key], judges[key] = row, judge
        else:
            # Восстановление только ранее подтверждённого полного замера по его отпечатку.
            full = case.expected
        require(rows[key]["prefix"] == prefix(history), "history changed")
        if judges[key]["verified"]:
            require(judges[key]["measurement"] == digest([case.fingerprint, full]), "changed measurement")
            measured = full
        if index % 2:
            require(measured, "neither full run confirmed the next history input")
            history.append((case.fingerprint, measured))
    require(plan["versions"] == versions(), "changed environment during execution")
    return recount(out)
