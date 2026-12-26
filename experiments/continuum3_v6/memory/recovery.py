"""Отдельные одноразовые БД: rollback, смена клиента и обрыв процесса у COMMIT."""

from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from . import Journal
from .journal import _json
from .profile import Stages


BASE = dict(op="put", id="a", scope="checkout", version="v1", conditions="prod",
            key="amount", source="schema", source_version="r1", payload={"price": 10})
FEE = {**BASE, "id": "f", "key": "fee", "payload": 1, "requires": ["amount"]}
WITHDRAW = dict(op="withdraw", id="w", target="a", reason="drift")
SELECT = dict(op="select", scope="checkout", version="v1", conditions="prod", keys=["amount", "fee"])


def snapshot(journal, expected):
    rev = len(expected)
    changes = journal.query({"op": "changes"})
    selected = journal.query(SELECT)
    old = journal.query({**SELECT, "at": 1})
    audit = journal.query({"op": "audit"})
    settings = dict(query="amount", version="project:v1", conditions="prod")
    indexed = journal.store.next_step(**settings)
    scanned = journal.store.next_step(**settings, full_scan=True)
    ready = journal.store.status()["index_ready"]
    use = [d["claim"] for d in indexed["decisions"] if d["action"] == "use"]
    checks = [d["claim"] for d in indexed["warnings"] if d["action"] == "recheck"]
    if rev == 1:
        actions, permitted, warnings = ["use", "exclude"], ["c:amount"], []
    elif WITHDRAW in expected:
        actions, permitted, warnings = ["recheck", "recheck"], [], ["c:amount", "c:fee"]
    else:
        actions, permitted, warnings = ["use", "use"], ["c:amount", "c:fee"], []
    if (changes != dict(rev=rev, events=expected, next=None) or not ready or scanned != indexed
            or permitted != use or warnings != checks or audit != dict(rev=rev, ok=True)
            or [r["action"] for r in selected["rows"]] != actions
            or [r["action"] for r in old["rows"]] != ["use", "exclude"]):
        raise RuntimeError("index, prefix, current state or snapshot differs")
    return dict(changes=changes, selected=selected, old=old, audit=audit,
                index_ready=ready, full_scan_equal=scanned == indexed, use=use, warnings=checks)


def interrupted(db, wheel, event, phase):
    prefix = [BASE] if event["op"] == "put" else [BASE, FEE]
    with Journal(db, wheel=wheel) as journal:
        for command in prefix:
            journal.apply(command)
    args = [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".crash", str(db), phase]
    if wheel:
        args += ["--wheel", str(wheel)]
    child = subprocess.run(args, input=_json(event).encode(), capture_output=True, timeout=120)
    committed = phase == "after"
    if child.returncode != (72 if committed else 71) or child.stdout or child.stderr:
        raise RuntimeError(f"unexpected boundary: {child.returncode}: {child.stderr.decode()}")
    completed = prefix + [event]
    start = perf_counter_ns()
    with Journal(db, wheel=wheel) as reopened:
        open_ns = perf_counter_ns() - start
        recovered = snapshot(reopened, completed if committed else prefix)
        replies = [reopened.apply(event), reopened.apply(event)]
        if replies != [dict(rev=len(completed), repeated=v) for v in (committed, True)]:
            raise RuntimeError("wrong retry acknowledgement")
        restored = snapshot(reopened, completed)
    with Journal(db, wheel=wheel) as second:
        if snapshot(second, completed) != restored:
            raise RuntimeError("restart changed state")
    return dict(phase=phase, action=event, exit=child.returncode, stdout=child.stdout.decode(),
                stderr=child.stderr.decode(), open_ns=open_ns, recovered=recovered, retries=replies,
                restored=restored, second_open_equal=True)


def rollback(db, wheel):
    # Ошибка проверки выбранного вывода возникает *после* вставки и обновления индекса.
    # Профиль вне отказа не нужен: наблюдаем сам SQLite rollback.
    with Journal(db, wheel=wheel) as journal:
        journal.apply(BASE)
        previous = snapshot(journal, [BASE])
        task, = journal.mapping()
        stages = Stages(type(journal.store))
        if sys.getprofile():
            raise RuntimeError("profile already active")
        sys.setprofile(stages)
        try:
            journal.store.checkpoint_task(
                task["task_id"], "Never store", "Invalid selected", expected_revision=task["revision"],
                release=False, entries=[dict(kind="claim", id="c:probe", text="invalid", scope="checkout",
                                             requires=[])], selected=["c:missing-check"], strict=True)
        except ValueError as exc:
            if str(exc) != "unknown selected claim":
                raise
            message = str(exc)
        else:
            raise RuntimeError("expected transaction rejection")
        finally:
            sys.setprofile(None)
        if stages.calls["rollback"] != 1 or stages.calls["commit"] or not stages.exclusive["search_index"]:
            raise RuntimeError("rollback after index update not observed")
        if snapshot(journal, [BASE]) != previous:
            raise RuntimeError("rollback changed state")
    with Journal(db, wheel=wheel) as reopened:
        current = snapshot(reopened, [BASE])
        if current != previous:
            raise RuntimeError("rollback did not survive reopen")
    return dict(error=message, sql_calls=dict(stages.calls), index_work_ns=stages.exclusive["search_index"],
                baseline=previous, reopened=current)


def other_client(db, wheel):
    with Journal(db, wheel=wheel) as first:
        first.apply(BASE)
        first.apply(FEE)
        previous = snapshot(first, [BASE, FEE])
        with Journal(db, wheel=wheel) as other:
            other.apply(WITHDRAW)
        stale = first.query({**SELECT, "cursor": 2})
        current = snapshot(first, [BASE, FEE, WITHDRAW])
        if stale != dict(rev=3, error="stale_cursor") or not first.apply(WITHDRAW)["repeated"]:
            raise RuntimeError("did not observe change from second client")
    return dict(baseline=previous, stale_cursor=stale, refreshed=current)


def verify(work: Path, wheel):
    return dict(
        rollback=rollback(work / "rollback.db", wheel),
        external=other_client(work / "external.db", wheel),
        crashes=[interrupted(work / f"{event['op']}-{phase}.db", wheel, event, phase)
                 for event in (FEE, WITHDRAW) for phase in ("before", "after")],
    )
