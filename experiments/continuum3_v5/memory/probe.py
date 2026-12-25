"""Открытая проверка границы Store и адаптера. Не независимый оценщик V."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
from time import perf_counter_ns

from continuum_next import Store, __version__

from . import Journal


def _native(path):
    """После ввода исходной истории — только API ядра, без Journal."""
    keys = ["amount", "shipping", "billing", "date", "forbid", "amount"]
    with Journal(path) as journal:
        for i, key in enumerate(keys):
            event = dict(op="put", id=f"o{i}", key=key, scope="shop", version="v1",
                         source="schema", source_version="r1", payload={"type": "int"},
                         conditions="test" if i == 5 else "prod",
                         requires=["amount"] if key in ("shipping", "billing") else [])
            journal.apply(event)
        task = journal.mapping()[-1]
    states = []
    for version, previous in [("r1", None), ("r2", "r1"), ("r1", "r2")]:
        store = Store(path, actor="transfer5", strict=True, create=False)
        state = dict(version=version, previous=previous)
        if previous:
            signal = dict(source='["shop","amount","schema"]', conditions="prod",
                          previous_version=previous, version=version, reason="schema change")
            preview = store.impact(**signal)
            state["status"] = store.impact(**signal, confirm=preview["digest"])["status"]
            store = Store(path, actor="transfer5", strict=True, create=False)
            state["retry"] = store.impact(**signal, confirm=preview["digest"])["status"]
            if (state["status"], state["retry"]) != ("applied", "repeated"):
                raise AssertionError(state)
        opts = dict(query="shipping", version="project:v1", conditions="prod")
        start = perf_counter_ns()
        indexed = store.next_step(**opts)
        middle = perf_counter_ns()
        scanned = store.next_step(**opts, full_scan=True)
        end = perf_counter_ns()
        state.update(index_ns=middle - start, full_scan_ns=end - middle, equal=indexed == scanned,
                     use=[d["claim"] for d in indexed["decisions"] if d["action"] == "use"],
                     recheck=[d["claim"] for d in indexed["warnings"] if d["action"] == "recheck"])
        expected = ["c:" + k for k in (keys[3:5] if previous else keys[:5])]
        blocked = ["c:" + k for k in keys[:3]] if previous else []
        if not state["equal"] or state["use"] != expected or state["recheck"] != blocked:
            raise AssertionError(state)
        old = store.select(task["task_id"], ["c:shipping"], revision=task["revision"],
                           version="project:v1", conditions="prod", strict=True)
        test = store.select(task["task_id"], ["c:amount"], version="project:v1",
                            conditions="test", strict=True)
        state.update(old=old["included"][0]["id"], test=test["included"][0]["evidence"][0]["id"],
                     events=store.audit()["events"])
        if state["test"] != "e:o5" or state["old"] != "c:shipping":
            raise AssertionError(state)
        states.append(state)
    return states


def _panel(stream, path):
    raw = stream.read_bytes()
    operations = [json.loads(line) for line in raw.splitlines()]
    segments, events = [], []
    digest = sha256()
    journal = Journal(path)
    try:
        for event in operations:
            if event["op"] == "reopen":
                journal.close()
                segments.append(journal.metrics())
                journal = Journal(path)
                continue
            if event["op"] in ("put", "withdraw"):
                result = journal.apply(event)
                if not result["repeated"]:
                    events.append(event)
            else:
                result = journal.query(event)
            digest.update((json.dumps(result, sort_keys=True, ensure_ascii=False) + "\n").encode())
    finally:
        journal.close()
    segments.append(journal.metrics())
    recovered = []
    with Journal(path) as reopened:
        check = reopened.query({"op": "audit"})
        while True:
            page = reopened.query(dict(op="changes", after=len(recovered), limit=100))
            recovered.extend(page["events"])
            if page["next"] is None:
                break
        if recovered != events or reopened.mapping() != journal.mapping():
            raise AssertionError("event or ID map mismatch after reopen")
    total = sum(s["elapsed_ns"] for s in segments)
    return dict(input=stream.name, sha256=sha256(raw).hexdigest(),
                operations=Counter(e["op"] for e in operations), answers_sha256=digest.hexdigest(),
                elapsed_ns=total, adapter_fraction=sum(s["adapter_ns"] for s in segments) / total,
                segments=segments, recovery=reopened.metrics(), audit=check, mapping=reopened.mapping())


def main(output, *streams):
    destination = Path(output)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        data = dict(utc=datetime.now(timezone.utc).isoformat(), version=__version__,
                    python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                    native=_native(Path(work) / "native.db"),
                    panels=[_panel(Path(s), Path(work) / f"panel{i}.db") for i, s in enumerate(streams)])
    with destination.open("x", encoding="utf-8", newline="\n") as result:
        json.dump(data, result, ensure_ascii=False, indent=2)
        result.write("\n")
    for panel in data["panels"]:
        print(panel["input"], panel["audit"], panel["elapsed_ns"], panel["adapter_fraction"])


if __name__ == "__main__":
    main(*sys.argv[1:])
