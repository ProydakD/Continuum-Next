"""Автономные контроли SQL, вне расчёта показателей II и V."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from .journal import Journal
from .recovery import check
from .storage import encode


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def workload(branch):
    """Массив шире LRU, затем горячее множество 64 и отзыв общего предка."""
    ctx = dict(scope=branch, version="v1", conditions="prod")
    keys = [f"k{i}" for i in range(160)]
    width = 8 if branch == "dev" else 10
    for i, key in enumerate(keys):
        parents = [keys[i-1]] if i % width else []
        if i % width >= 2:
            parents.append(keys[i-2])
        yield dict(op="put", id=f"p{i}", key=key, source="probe", source_version="r1",
                   payload={"field": key}, requires=parents, **ctx)
    for start in range(0, len(keys), 8):
        yield dict(op="select", keys=keys[start:start+8], **ctx)
    for _ in range(3):
        for start in range(96, 160, 8):
            yield dict(op="select", keys=keys[start:start+8], **ctx)
    hot = dict(op="select", keys=["k120", "k124", "k127", "k159"], **ctx)
    yield dict(op="withdraw", id="w", target="p120", reason="replaced")
    yield hot
    yield dict(hot, at=160)
    yield dict(hot, version="v2")
    yield dict(hot, conditions="stage")
    yield dict(op="put", id="p-new", key="k120", source="other", source_version="r2",
               payload={"field": "k120"}, requires=[], **ctx)
    yield hot
    yield dict(op="reopen")
    yield hot
    yield dict(op="audit")


def record(stream, value):
    stream.write(encode(value).encode() + b"\n")


def run(path, case, commands, capacity, events, expected):
    replies = []
    counters = []
    clocks = []
    journal = Journal(path, cache_size=capacity)
    try:
        settings = {name: journal.db.execute(f"PRAGMA {name}").fetchone()[0] for name in
                    ("page_size", "journal_mode", "synchronous", "foreign_keys", "wal_autocheckpoint")}
        for step, command in enumerate(commands, 1):
            op = command["op"]
            start = perf_counter_ns()
            if op == "reopen":
                counters.append(journal.cache_info())
                journal.close()
                journal = Journal(path, cache_size=capacity)
                reply = None
            elif op in ("put", "withdraw"):
                reply = journal.apply(command)
            else:
                reply = journal.query(command)
            elapsed = perf_counter_ns() - start
            if op == "select":
                clocks.append(elapsed)
            actual = digest(reply)
            valid = op == "reopen" or expected[len(replies)] == actual
            record(events, dict(case=case, arm=f"sql-{capacity}", project=case, step=step,
                                visible_sha256=digest(command), action=op, result=reply,
                                reply_sha256=actual, cost={"latency_ns": elapsed},
                                violations=[] if valid else ["reply"]))
            if not valid:
                raise AssertionError((case, step, expected[len(replies)], actual))
            if op != "reopen":
                replies.append(reply)
        counters.append(journal.cache_info())
        audit = journal.query({"op": "audit"})
    finally:
        journal.close()
    check(len(expected), len(replies))
    return dict(case=case, capacity=capacity, settings=settings, audit=audit,
                replies=len(replies), reply_sha256=digest(replies), cache=counters,
                select_ns=sum(clocks), select_count=len(clocks), file_bytes=path.stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, required=True)
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    fixture = args.kit / "evidence/open-i-iii.json"
    expected = json.loads(fixture.read_bytes())["II"]
    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "tools/check_i_iii.py"]
    probe = subprocess.run(command, cwd=args.kit, capture_output=True, timeout=90)
    check((probe.returncode, probe.stderr), (0, b""))
    check(json.loads(probe.stdout)["II"], expected)

    batches = {"open-II": expected["commands"], "dev": list(workload("dev")),
               "check": list(workload("check"))}
    sizes = {"open-II": (128, 0), "dev": (32, 0, 128), "check": (128, 0)}
    with (out / "assignments.jsonl").open("xb") as assignments:
        for case, commands in batches.items():
            record(assignments, dict(case=case, project=case, capacities=sizes[case],
                                     commands=commands, sha256=digest(commands)))

    # Эталон используется только драйвером, не индексом или журналом.
    from ..oracle import replay
    runs = []
    with tempfile.TemporaryDirectory(dir=out) as temp, (out / "events.jsonl").open("xb") as events:
        for case, commands in batches.items():
            reference = replay(commands)
            steps = list(map(digest, reference))
            if case == "open-II":
                check(steps, expected["step_sha256"])
                check(digest(reference), expected["reply_sha256"])
            for capacity in sizes[case]:
                path = Path(temp) / f"{case}-{capacity}.db"
                row = run(path, case, commands, capacity, events, steps)
                check(row["reply_sha256"], digest(reference))
                runs.append(row)
                print(case, capacity, row["replies"], row["reply_sha256"])
    diagnostic = dict(started=started, ended=datetime.now(timezone.utc).isoformat(),
                      python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                      fixture_sha256=sha256(fixture.read_bytes()).hexdigest(),
                      tool_sha256=sha256((args.kit / command[-1]).read_bytes()).hexdigest(),
                      tool_exit=probe.returncode, tool_stdout_sha256=sha256(probe.stdout).hexdigest(),
                      runs=runs)
    (out / "diagnostic.json").write_bytes(encode(diagnostic).encode())


if __name__ == "__main__":
    main()
