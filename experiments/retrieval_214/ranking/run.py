"""Парные прогоны Python API. Пакеты загружаются в отдельных процессах."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch

from fixtures import (BASE, WATCH_FILE, digest, dump, git, load_package, note, prepare, project,
                      seeded_events, watch_checkout)

TIMEOUT = 1800


def read(path):
    return json.loads(path.read_text("utf-8"))


def timed(call, *args, **kwargs):
    started = time.perf_counter_ns()
    result = call(*args, **kwargs)
    return result, (time.perf_counter_ns() - started) / 1e6


def index_size(conn):
    """dbstat не входит в некоторые сборки SQLite для Windows."""
    with closing(sqlite3.connect(":memory:")) as scratch:
        conn.backup(scratch)

        def occupied():
            pages = scratch.execute("PRAGMA page_count").fetchone()[0]
            free = scratch.execute("PRAGMA freelist_count").fetchone()[0]
            return (pages - free) * scratch.execute("PRAGMA page_size").fetchone()[0]

        before = occupied()
        names = [name for name, in scratch.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'search_*'")]
        for name in names:
            if not re.fullmatch(r"search_[a-z0-9_]+", name):
                raise ValueError(name)
            scratch.execute(f"DROP TABLE {name}")
        return dict(database_bytes=before, index_bytes=before - occupied(), index_tables=sorted(names))


@contextmanager
def counters(store):
    """Обособленный диагностический прогон без влияния на замеры wall time."""
    from continuum_next import search_index

    connect, replay, decode = store._connect, store._replay, store._decode
    snapshot = search_index._snapshot
    journal_ids, snapshot_ids = set(), set()
    counts = Counter(sql=0, events_sql=0, search_sql=0, vm_1000=0, replay=0, decoded=0, snapshot=0)

    def trace(statement):
        counts["sql"] += 1
        counts["events_sql"] += int(bool(re.search(r"\bevents\b", statement, re.I)))
        counts["search_sql"] += int("search_" in statement.lower())

    def progress():
        counts["vm_1000"] += 1
        return 0

    def counted_connect(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(trace)
        conn.set_progress_handler(progress, 1000)
        return conn

    def counted_replay(conn, task_id, *args, **kwargs):
        journal_ids.add(task_id)
        counts["replay"] += 1
        return replay(conn, task_id, *args, **kwargs)

    def counted_decode(row):
        counts["decoded"] += 1
        return decode(row)

    def counted_snapshot(conn, workspace, task_id):
        snapshot_ids.add(task_id)
        counts["snapshot"] += 1
        return snapshot(conn, workspace, task_id)

    def report():
        return dict(counts, journal_ids=len(journal_ids), snapshot_ids=len(snapshot_ids),
                    distinct_ids=len(journal_ids | snapshot_ids))

    with (patch.object(store, "_connect", counted_connect), patch.object(store, "_replay", counted_replay),
          patch.object(store, "_decode", counted_decode), patch.object(search_index, "_snapshot", counted_snapshot)):
        yield report


def invoke(store, case, route, cursor=None, *, scan=False):
    from continuum_next.context import PAGE_OVERHEAD

    args = {key: case[key] for key in ("query", "version", "conditions")}
    if route == "next_step":
        return store.next_step(store.scope, **args, max_bytes=4096, cursor=cursor, full_scan=scan)
    args.update(page=cursor or "first", limit=5, strict=True, require_origin=True, require_match=True)
    if route == "recall" and not scan:
        return store.recall(**args, include_archive=False)
    return store.context(workspace=store.scope, **args, task_id=case["task_id"], for_use=True, semantic=True,
                         full_scan=scan, max_bytes=12288 + PAGE_OVERHEAD)


def normalized(pages):
    """Сохраняем границы и всё содержимое кроме непрозрачных токенов."""
    result = []
    for page in pages:
        current = page.get("current", page).copy()
        current["next_page"] = bool(current["next_page"])
        if isinstance(current.get("cursor"), str):
            current["cursor"] = True
        result.append(current)
    return result


def walk(store, case, route, *, scan=False, counts=None):
    from continuum_next.ledger import canonical

    cursor = None
    seen = set()
    pages, timings = [], []
    while True:
        if cursor in seen or len(pages) >= 5000:
            raise RuntimeError("Pagination loop or more than 5000 pages")
        seen.add(cursor)
        result, elapsed = timed(invoke, store, case, route, cursor, scan=scan)
        pages.append(result)
        timings.append(dict(elapsed_ms=elapsed, bytes=len(canonical(result).encode())))
        if counts:
            timings[-1]["cumulative"] = counts()
        body = result.get("current", result)
        cursor = body["next_page"]
        if not cursor:
            break
    cost = dict(calls=len(pages), pages=len(pages), bytes=sum(t["bytes"] for t in timings),
                elapsed_ms=sum(t["elapsed_ms"] for t in timings), first=timings[0], per_page=timings)
    return pages, cost


def restart(store, case, route, cursor):
    from continuum_next import ConflictError

    if not cursor:
        return {"rejected": False, "reason": "missing cursor"}
    try:
        invoke(store, case, route, cursor)
    except (ValueError, ConflictError) as error:
        return dict(rejected="restart" in str(error).lower(), reason=str(error))
    return dict(rejected=False, reason="cursor accepted")


def changed_watch(store, case, route, cursor, watch):
    source, original = watch
    source.write_bytes(original.replace(b'2.13.0', b'2.13.9'))
    try:
        same = git(source.parent, "rev-parse", "HEAD") == BASE
        dirty = bool(git(source.parent, "status", "--porcelain"))
        return dict(**restart(store, case, route, cursor), same_head=same, dirty=dirty)
    finally:
        source.write_bytes(original)


def read_case(store, case, route, first_round, watch):
    from continuum_next.ledger import canonical

    warmup, warmup_ms = timed(invoke, store, case, route)
    pages, cost = walk(store, case, route)
    body = normalized(pages)
    row = dict(warmup_ms=warmup_ms, cost=cost, digest=digest(canonical(body)),
               stable_first=normalized([warmup]) == body[:1])
    if not first_round:
        return row
    scan, scan_cost = walk(store, case, route, scan=True)
    with counters(store) as counts:
        measured, traced = walk(store, case, route, counts=counts)
        row["counts"] = dict(first=traced["first"]["cumulative"], total=counts())
    row.update(actual=pages, full_scan=scan, scan_cost=scan_cost,
               traced_same=normalized(measured) == body, full_scan_same=normalized(scan) == body)
    if case["family"] == "scale" and "/" in case["query"]:
        with counters(store) as counts:
            measured, _ = walk(store, case, route, scan=True)
            row["scan_counts"] = counts()
            row["traced_same"] &= normalized(measured) == normalized(scan)
    cursor = pages[0].get("current", pages[0])["next_page"]
    if cursor:
        row["conditions_change"] = restart(store, dict(case, conditions="alternate"), route, cursor)
    if case["state"] == "clean" and route != "next_step":
        row["watch_change"] = changed_watch(store, case, route, cursor, watch)
    return row


def routes(case):
    return ["context"] if case["task_id"] else ["context", "recall", "next_step"]


@contextmanager
def watch_state(path, state):
    if not state:
        yield None
        return
    source = path / WATCH_FILE
    original = source.read_bytes()
    try:
        if state == "dirty":
            source.write_bytes(original.replace(b'2.13.0', b'2.13.9'))
        elif state == "missing":
            source.unlink()
        if git(path, "rev-parse", "HEAD") != BASE:
            raise RuntimeError("Git HEAD changed")
        if bool(git(path, "status", "--porcelain")) != (state != "clean"):
            raise RuntimeError(f"Unexpected worktree status: {state}")
        yield source, original
    finally:
        source.write_bytes(original)


def measure_snapshot(inputs, root, name, spec, cases, first_round, emit):
    from continuum_next.memory import ProjectStore

    # Варианты идут последовательно. Путь checkout входит в привязку watch,
    # поэтому держим общую Git-копию и отдельные профили с копиями БД.
    trees = root.parent / "_trees"
    trees.mkdir(exist_ok=True)
    if spec["project"] == "watch" and not (trees / "watch").exists():
        watch_checkout(inputs / "trees" / "watch", trees / "watch")
    binding = project(trees, root / name, spec["project"])
    binding.db.parent.mkdir(exist_ok=True)
    frozen = (inputs / (name + ".sqlite3")).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(frozen, uri=True)) as src, closing(sqlite3.connect(binding.db)) as dest:
        src.backup(dest)
    store, open_ms = timed(ProjectStore, binding, actor="experiment", strict=True)
    report, rebuild_ms = timed(store.rebuild_index, store.scope)
    audit = store.audit(store.scope, anchor=spec["anchor"], diagnostics=True)
    if not audit["index_ready"]:
        raise RuntimeError("Index not ready after rebuild")
    with closing(sqlite3.connect(binding.db)) as observer:
        initial = observer.execute("PRAGMA data_version").fetchone()
        info = dict(open_ms=open_ms, rebuild_ms=rebuild_ms, index=report, audit=audit)
        if first_round:
            info.update(index_size(observer))
        first_case = next(iter(cases.values()))
        _, info["first_query_ms"] = timed(invoke, store, first_case, "context")
        for key, case in cases.items():
            with watch_state(binding.location.root, case["state"]) as watch:
                for route in routes(case):
                    try:
                        result = read_case(store, case, route, first_round, watch)
                    except Exception as error:
                        result = dict(status="error", error=f"{type(error).__name__}: {error}")
                    emit(dict(case_id=key, route=route, snapshot=spec["anchor"], **result))
        info["read_only"] = initial == observer.execute("PRAGMA data_version").fetchone()
        if first_round:
            store.audit(store.scope, anchor=spec["anchor"])
    if spec["project"] == "scale":
        item = note("New record", "extra", "records/latest.bin")
        with seeded_events("write-" + name):
            saved, info["write_ms"] = timed(store.remember, **item)
        if not saved["created"]:
            raise RuntimeError("Expected a new measurement")
    emit(dict(maintenance=name, snapshot=spec["anchor"], **info))


def worker(inputs, root, repo, number, variant):
    package = load_package(repo)
    plan = read(inputs / "inputs.json")
    root.mkdir(exist_ok=True)
    with (root / f"round-{number}.jsonl").open("x", encoding="utf-8", newline="\n") as out:
        def emit(row):
            record = dict(variant=variant, round=number, seed=plan["seed"], split=plan["split"], **row)
            out.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()

        emit(dict(package=package))
        for name, spec in plan["snapshots"].items():
            cases = {key: case for key, case in plan["cases"].items() if case["snapshot"] == name}
            measure_snapshot(inputs, root, name, spec, cases, number == 1, emit)


def run(inputs, output, variants):
    plan = read(inputs / "inputs.json")
    names = {}
    for pair in variants:
        name, sep, repo = pair.partition("=")
        if not sep or not repo or name in names or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
            raise ValueError("Expected distinct name=path pairs")
        names[name] = Path(repo).resolve(strict=True)
    output.mkdir(parents=True)
    rounds = 2 if plan["smoke"] else 6
    orders = [list(names) if index % 2 == 0 else list(reversed(names)) for index in range(rounds)]
    dump(output / "schedule.json", dict(orders=orders, timeout=TIMEOUT,
                                         inputs=digest((inputs / "inputs.json").read_text("utf-8"))))
    failures = []
    for number, order in enumerate(orders, 1):
        for name in order:
            print(f"Round {number}/{rounds}: {name}", flush=True)
            command = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "_worker",
                       str(inputs), str(output / name), str(names[name]), str(number), name]
            try:
                status = subprocess.run(command, timeout=TIMEOUT).returncode
            except subprocess.TimeoutExpired:
                status = "timeout"
            if status:
                failures.append(dict(variant=name, round=number, status=status))
                dump(output / "errors.json", failures)
    return 2 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("prepare")
    build.add_argument("--repo", type=Path, required=True)
    build.add_argument("--git", type=Path, default=Path.cwd())
    build.add_argument("--inputs", type=Path, required=True)
    build.add_argument("--smoke", action="store_true")
    trial = commands.add_parser("run")
    trial.add_argument("--inputs", type=Path, required=True)
    trial.add_argument("--output", type=Path, required=True)
    trial.add_argument("--variant", action="append", required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.repo.resolve(strict=True), args.git.resolve(strict=True), args.inputs.resolve(), args.smoke)
        return 0
    return run(args.inputs.resolve(strict=True), args.output.resolve(), args.variant)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_worker"]:
        worker(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), int(sys.argv[5]), sys.argv[6])
    else:
        sys.exit(main())
