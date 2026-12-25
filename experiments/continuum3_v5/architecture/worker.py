"""Один процесс, одна ветвь, один сегмент между перезапусками. Без эталона."""

from collections import Counter
import importlib
import json
from pathlib import Path
import resource
import sqlite3
import sys
import time


def footprint(path):
    return {f.name: f.stat().st_size for f in path.parent.glob(path.name + "*") if f.is_file()}


def indexes(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        try:
            count = db.execute(
                "SELECT coalesce(sum(pgsize), 0) FROM dbstat "
                "WHERE name IN (SELECT name FROM sqlite_schema WHERE type='index')").fetchone()[0]
        except sqlite3.OperationalError as exc:
            if "no such table: dbstat" not in str(exc):
                raise
            count = None
        return dict(index_bytes=count, page_size=db.execute("PRAGMA page_size").fetchone()[0],
                    wal=db.execute("PRAGMA journal_mode").fetchone()[0],
                    integrity=db.execute("PRAGMA integrity_check").fetchall())
    finally:
        db.close()


def segment(engine, path):
    clock = time.perf_counter_ns
    Journal = importlib.import_module(engine).Journal
    ready = clock()
    cpu_ready = time.process_time_ns()
    commands = json.load(sys.stdin)
    answers = []
    nanos = []
    cpu_start = time.process_time_ns()
    start = clock()
    journal = Journal(path)
    opened = clock()
    try:
        for command in commands:
            invoke = journal.apply if command["op"] in ("put", "withdraw") else journal.query
            mark = clock()
            result = invoke(command)
            nanos.append(clock() - mark)
            answers.append(result)
        live = footprint(path)
    finally:
        closing = clock()
        journal.close()
    finish = clock()
    cpu_end = time.process_time_ns()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    stats = dict(ready=ready, elapsed_ns=finish - start, cpu_ns=cpu_end - cpu_start,
                 startup_cpu_ns=cpu_ready, peak_rss_bytes=rss, open_ns=opened - start,
                 close_ns=finish - closing, live_bytes=live, closed_bytes=footprint(path),
                 count=Counter(c["op"] for c in commands), nanos=nanos)
    if hasattr(journal, "metrics"):
        stats["native"] = journal.metrics()
        stats["mapping"] = journal.mapping()
    json.dump(dict(stats=stats, answers=answers), sys.stdout, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    if sys.argv[1] == "inspect":
        print(json.dumps(indexes(Path(sys.argv[2]))))
    else:
        segment(sys.argv[1], Path(sys.argv[2]))
