"""Офлайн-передача двух задач сопровождения примеров Continuum новым процессам."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter_ns

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_next import Store
from continuum_next.compact import expand_context
from continuum_next.ledger import Ledger, canonical

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CASES = {"initial.json": "challenge.json", "plan.json": "plan-failure.json"}
QUERY = dict(conditions="local", version="fixtures")
BUDGET = 4096


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def elapsed(start):
    return round((perf_counter_ns() - start) / 1e6, 4)


class Meter:
    def __init__(self):
        self.calls = []

    def call(self, operation, fn, **args):
        start = perf_counter_ns()
        request = canonical(args).encode()
        response = canonical(fn(**json.loads(request))).encode()
        result = json.loads(response)
        self.calls.append(dict(operation=operation, request=len(request), response=len(response),
                               ms=elapsed(start)))
        return result

    def summary(self, start):
        return dict(ms=elapsed(start), calls=len(self.calls), trace=self.calls,
                    request_bytes=sum(c["request"] for c in self.calls),
                    response_bytes=sum(c["response"] for c in self.calls))


def publish(path, ledger):
    ledger.publish(json.loads(path.read_bytes()), "example", 1)


def prepare(root, name):
    source = root / name
    ledger = Ledger()
    publish(source, ledger)
    try:
        publish(source, ledger)
    except ValueError as exc:
        failed = str(exc)
    else:
        raise AssertionError("duplicate fixture unexpectedly accepted")
    step = CASES[name]
    sha = digest(source)
    result = "Пример принимается в пустой Ledger"
    note = dict(source=name, sha256=sha, decision=result, failed=failed, next_step=step,
                if_changed="recheck", **QUERY)
    meter = Meter()
    start = perf_counter_ns()
    meter.call("write_note", lambda note: (root / "note.json").write_bytes(canonical(note).encode()), note=note)
    writes = dict(note=meter.summary(start))
    meter = Meter()
    start = perf_counter_ns()
    store = Store(root / "journal.db", watch=root / "watch.json", actor="writer")
    key = meter.call("create", store.create_task, title=name, objective="Проверить продолжение примера",
                     version=QUERY["version"], next_step=step)["id"]
    meter.call("claim", store.claim_task, task_id=key, expected_revision=1)
    entries = [
        dict(kind="claim", id="valid", text=result),
        dict(kind="evidence", id="publication", claim="valid", text="Ledger.publish",
             sha256=sha, conditions=QUERY["conditions"], source=name, stance="supports"),
        dict(kind="attempt", id="duplicate", text="Повторная публикация в тот же журнал",
             hypotheses=["valid"], status="failed", result=failed, seconds=0, cost=0, source=name,
             evidence_id="publication", retry_when="Изменились ID", **QUERY)]
    meter.call("checkpoint", store.checkpoint_task, task_id=key, next_step=step, result=result,
               expected_revision=2, entries=entries)
    writes["continuum"] = meter.summary(start)
    return dict(task=key, writes=writes, failed=failed, sha256=sha)


def resume(root, name, key, mode):
    meter = Meter()
    start = perf_counter_ns()
    step = None
    failed_seen = False
    if mode == "note":
        note = meter.call("read_note", lambda: json.loads((root / "note.json").read_bytes()))
        current = meter.call("measure", lambda source: digest(root / source), source=note["source"])
        warning = current != note["sha256"]
        action = note["if_changed"] if warning else "use"
        binding = note["source"] == name and all(note[k] == v for k, v in QUERY.items())
        failed_seen = bool(note["failed"])
        step = note["next_step"]
    else:
        store = Store(root / "journal.db", watch=root / "watch.json", actor="reader", create=False)
        if mode == "brief":
            card = meter.call("brief", store.brief, task_id=key, max_bytes=BUDGET, **QUERY)
            binding = card["task"]["task_id"] == key and card["task"]["revision"] == 3
            warning = bool(card["warnings"])
            action = (card["warnings"] or card["decisions"])[0]["action"]
            step = card["proposed"].get("next_step")
            failed_seen = any(r["attempt"] == "duplicate" for r in card["failures"])
        else:
            context = meter.call("context", store.context, task_id=key, for_use=True, max_bytes=BUDGET, **QUERY)
            match = context["matches"][0]
            binding = match["task_id"] == key and match["revision"] == 3
            action = match["claims"][0]["action"]
            warning = action == "recheck"
        if action == "use" and (not step or not failed_seen):
            history = meter.call("handoff", store.handoff, task_id=key, revision=3)
            step = history["task"]["next_step"]
            failed_seen = any(r["status"] == "failed" for r in history["attempts"])
    stats = meter.summary(start)
    # Действие выполняется после остановки таймера восстановления. Код из записки не запускаем.
    ledger = Ledger()
    try:
        publish(root / name, ledger)
        if action == "use":
            if step not in CASES.values():
                raise ValueError("unexpected continuation")
            publish(root / step, ledger)
        outcome = "passed"
    except ValueError as exc:
        outcome = str(exc)
    return dict(**stats, action=action, warning=warning, binding=binding, step=step if action == "use" else None,
                failed_seen=failed_seen, outcome=outcome)


def capacity(root):
    store = Store(root / "capacity.db")
    key = store.create_task("Серия", "Проверка", "Сравнить")["id"]
    store.claim_task(key, expected_revision=1)
    entries = [dict(kind="claim", id=f"sample{i}", text="Пример") for i in range(50)]
    store.checkpoint_task(key, "Сравнить", "Примеры", expected_revision=2, entries=entries)
    result = {}
    for mode in ("native", "fit_compact"):
        obj = store.context(task_id=key, max_bytes=BUDGET, fit_compact=mode == "fit_compact", for_use=True)
        result[mode] = dict(bytes=len(canonical(obj).encode()), claims=len(expand_context(obj)["matches"][0]["claims"]))
    return result


def reader(root, name, task, mode):
    start = perf_counter_ns()
    output = subprocess.check_output([sys.executable, str(Path(__file__).resolve()), "--read",
                                      str(root), name, task, mode], cwd=root)
    return dict(**json.loads(output), process_ms=elapsed(start))


def run():
    trials, writers = [], {}
    with tempfile.TemporaryDirectory() as work:
        for name, continuation in CASES.items():
            root = Path(work) / name.split(".")[0]
            root.mkdir()
            for fixture in (name, continuation):
                (root / fixture).write_bytes((EXAMPLES / fixture).read_bytes())
            spec = dict(kind="file", path=name, source=name, conditions=QUERY["conditions"])
            (root / "watch.json").write_bytes(canonical(dict(workspace="lab", sources=[spec])).encode())
            writers[name] = prepared = prepare(root, name)
            for phase in ("original", "neighbor", "changed"):
                if phase == "neighbor":
                    (root / continuation).write_bytes((root / continuation).read_bytes() + b"\n")
                if phase == "changed":
                    entries = json.loads((root / name).read_bytes())
                    entries[0]["id"] = "renamed"
                    (root / name).write_bytes(canonical(entries).encode())
                changed = phase == "changed"
                for mode in ("note", "continuum", "brief"):
                    trial = reader(root, name, prepared["task"], mode)
                    used = trial["action"] == "use"
                    correct = (trial["action"] == ("recheck" if changed else "use") and trial["binding"]
                               and (trial["outcome"] != "passed" if changed else
                                    trial["outcome"] == "passed" and trial["step"] == continuation))
                    trials.append(dict(fixture=name, phase=phase, mode=mode, **trial, correct=correct,
                                       stale_use=used and changed, missed_warning=changed and not trial["warning"],
                                       repeat=not used and not changed, binding_error=not trial["binding"]))
        return dict(executor="python", api_calls=0, tokens=None, budget=BUDGET, capacity=capacity(Path(work)),
                    writers=writers, trials=trials)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--read"]:
        print(json.dumps(resume(Path(sys.argv[2]), *sys.argv[3:])))
    else:
        print(json.dumps(run(), indent=2))
