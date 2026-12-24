"""Локальный замер E6. Все базы создаются заново, путь к существующей БД не принимается."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
import cProfile
from hashlib import sha256
import json
import math
import multiprocessing
import os
from pathlib import Path
import platform
import pstats
import sqlite3
import statistics
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID


SIZES = (100, 1_000, 10_000)
GRAPHS = ((1, 1), (16, 1), (2, 8))
COLD, WARM, ROUNDS = 10, 30, 10


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def fingerprint(root: Path) -> str:
    files = sorted((root / "continuum_next").glob("*.py"))
    require(len(files) > 0, "missing source tree")
    return sha256(b"".join(p.name.encode() + b"\0" + sha256(p.read_bytes()).digest() for p in files)).hexdigest()


def timings(values: list[float]) -> dict:
    values = [round(v * 1000, 4) for v in values]
    return dict(n=len(values), mean=round(statistics.mean(values), 4), p50=statistics.median(values),
                p95=sorted(values)[math.ceil(len(values) * .95) - 1], ms=values)


def _key(number):
    return UUID(int=number).hex


def graph(depth: int, width: int) -> list:
    entries, parents = [], []
    for level in range(depth):
        names = [f"c{level}.{n}" for n in range(width)]
        for key in names:
            entries.append(dict(kind="claim", id=key, text="projection", requires=parents))
            entries.append(dict(kind="evidence", id="e" + key, claim=key, text="reading",
                                source=f"meter/{key}.ts", stance="supports", conditions="dev", version="v1"))
        parents = names
    return entries


def seed(store, size: int):
    # Только подготовка: пакет в одной транзакции. Обычная запись измеряется отдельно без подмен.
    ids = iter(range(1, size + 1))
    with store._tx(write=True) as db, patch.object(store, "_tx", lambda **_: nullcontext(db)), \
            patch("continuum_next.store.uuid", SimpleNamespace(uuid4=lambda: UUID(int=next(ids)))), \
            patch("continuum_next.store.time", SimpleNamespace(time=lambda: 1_700_000_000)):
        for n in range(1, size + 1):
            task = store.create_task(f"Inventory bin {n}", "Check stock", f"Review bin {n}", version="v1")
            require(task["id"] == _key(n), "unstable ID")
            if n <= len(GRAPHS):
                store.claim_task(task["id"], expected_revision=1)
                store.checkpoint_task(task["id"], "Review", "Measured", expected_revision=2,
                                      entries=graph(*GRAPHS[n - 1]))


def storage(store) -> dict:
    # Считаем занятые страницы проекции, включая её индексы. dbstat есть не во всех сборках.
    with store._tx(write=True) as db:
        page = db.execute("PRAGMA page_size").fetchone()[0]
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        db.execute("SAVEPOINT footprint")
        for name in ("search_terms", "search_snapshots", "search_dirty"):
            db.execute(f"DROP TABLE {name}")
        index = db.execute("PRAGMA freelist_count").fetchone()[0] - free
        db.execute("ROLLBACK TO footprint")
        db.execute("RELEASE footprint")
    return dict(database_bytes=pages * page, search_index_bytes=index * page, page_size=page,
                free_bytes=free * page)


def _once(read):
    tick = perf_counter()
    answer = read()
    return perf_counter() - tick, answer


def _cold(db: Path, size: int) -> dict:
    # Таймер с открытия Store; интерпретатор отдельный, кеш ОС намеренно не сбрасываем.
    from continuum_next import Store

    elapsed, result = _once(lambda: Store(db, create=False, actor="reader").bootstrap())
    require(result["tasks"][0]["id"] == _key(size), "cold read")
    return dict(seconds=elapsed, pid=os.getpid(), **_process_stats())


def _process_stats():
    try:
        import psutil
    except ImportError:
        return dict(rss=None, peak_rss=None, read_ops=None)
    process = psutil.Process()
    info = process.memory_info()
    return dict(rss=info.rss, peak_rss=getattr(info, "peak_wset", None),
                read_ops=process.io_counters().read_count if hasattr(process, "io_counters") else None)


def probe(store, read):
    """Отдельный прогон без примеси трассировки в выборке времени."""
    connect = store._connect
    queries, ticks = [], 0

    def progress():
        nonlocal ticks
        ticks += 1
        return 0

    def traced():
        conn = connect()
        conn.set_trace_callback(queries.append)
        conn.set_progress_handler(progress, 100)
        return conn

    _process_stats()
    with patch.object(store, "_connect", traced), patch.object(store, "_decode", wraps=store._decode) as decode, \
            patch.object(json, "loads", wraps=json.loads) as parse:
        start = _process_stats()
        read()
        stop = _process_stats()
    result = dict(sql_statements=len(queries), sql_selects=sum(q.strip().startswith("SELECT") for q in queries),
                  json_parses=parse.call_count, events_read=decode.call_count, vm_100_steps=ticks,
                  process_reads=stop["read_ops"] - start["read_ops"] if start["read_ops"] is not None else None,
                  rss_after=stop["rss"], peak_rss=stop["peak_rss"])
    sql = next((q for q in queries if "FROM events AS latest" in q), None)
    if sql:
        with store._tx() as conn:
            conn.create_function("matches", 1, lambda _: 1)
            result["query_plan"] = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]
    return result


def profile(store) -> list:
    with cProfile.Profile() as calls:
        for _ in range(10):
            store.bootstrap()
    stats = pstats.Stats(calls).strip_dirs().stats
    return [dict(name=f"{name}:{line} {function}", calls=nc, own_ms=round(own * 1000, 3),
                 total_ms=round(total * 1000, 3))
            for (name, line, function), (_, nc, own, total, _) in
            sorted(stats.items(), key=lambda item: -item[1][2])[:8]]


def _client(db, actor, writer, size, barrier, rounds):
    from continuum_next import Store, ConflictError

    store = Store(db, actor=actor, create=False)
    results = []
    for n in range(rounds):
        key = _key(size - n)
        barrier.wait(timeout=45)
        started = perf_counter()
        if writer:
            try:
                task = store.claim_task(key, expected_revision=1)
                require(task["revision"] == 2, "wrong revision")
                outcome = "claimed"
            except ConflictError as exc:
                require("current revision is 2" in str(exc), "not a revision conflict")
                outcome = "conflict"
        else:
            tasks = store.bootstrap()["tasks"]
            require(len(tasks) == len({row["id"] for row in tasks}) == 12, "invalid reader snapshot")
            observed = next(row for row in tasks if row["id"] == key)
            require(observed["revision"] in (1, 2), "unexpected snapshot")
            outcome = "reader_rev" + str(observed["revision"])
        results.append((outcome, perf_counter() - started))
    return dict(actor=actor, pid=os.getpid(), rows=results)


def contention(store, size, *, rounds=ROUNDS) -> dict:
    ctx = multiprocessing.get_context("spawn")
    # Один и тот же барьер на каждый раунд. После первого раунда все процессы уже запущены.
    with ctx.Manager() as manager, ProcessPoolExecutor(max_workers=5, mp_context=ctx) as pool:
        gate = manager.Barrier(5)
        jobs = [pool.submit(_client, store.path, f"client-{i}", i < 2, size, gate, rounds) for i in range(5)]
        clients = [job.result(timeout=120) for job in jobs]
    classified = {"conflict": [], "claimed": [], "reader": []}
    for n in range(rounds):
        winners = []
        for client in clients:
            outcome, elapsed = client["rows"][n]
            classified["reader" if outcome.startswith("reader") else outcome].append(elapsed)
            if outcome == "claimed":
                winners.append(client["actor"])
        task = store.get_task(_key(size - n))
        require(winners == [task["lease_owner"]] and task["revision"] == 2, "lost or duplicate write")
    return dict(rounds=rounds, clients=clients, latency={k: timings(v) for k, v in classified.items()})


def measure(path: Path, size: int) -> dict:
    from continuum_next import Store

    store = Store(path, actor="reader")
    elapsed, _ = _once(lambda: seed(store, size))
    space = storage(store)
    audit = store.audit(diagnostics=True)
    require(audit["tasks"] == size and audit["index_ready"], "incomplete fixture")
    with ProcessPoolExecutor(max_workers=1, max_tasks_per_child=1,
                             mp_context=multiprocessing.get_context("spawn")) as pool:
        cold = [pool.submit(_cold, path, size).result(timeout=60) for _ in range(COLD)]
    reads = {"bootstrap": store.bootstrap, "miss": lambda: store.bootstrap(query="no-such-bin")}
    for n, (depth, width) in enumerate(GRAPHS, 1):
        reads[f"handoff_{depth}x{width}"] = lambda n=n: store.handoff(_key(n))
    warm = {}
    for name, read in reads.items():
        reference = read()
        if name.startswith("handoff"):
            require(all(c["state"] == "supported" for c in reference["claims"]), "broken graph")
        elif name == "miss":
            require(reference["tasks"] == [], "nonempty miss")
        else:
            require(len(reference["tasks"]) == 12, "short page")
        samples = []
        for _ in range(WARM):
            seconds, answer = _once(read)
            require(answer == reference, "unstable read")
            samples.append(seconds)
        warm[name] = dict(timing=timings(samples), probe=probe(store, read),
                          result_sha256=sha256(json.dumps(reference, sort_keys=True).encode()).hexdigest())
    hotspots = profile(store)
    race = contention(store, size)
    after = store.audit()
    require(after["events"] == audit["events"] + ROUNDS, "lost events after race")
    return dict(size=size, audit=audit, space=space, seed_batch_s=elapsed, cold_processes=cold,
                cold_bootstrap=timings([c["seconds"] for c in cold]), warm=warm,
                profile_10_bootstrap=hotspots, contention=race, events_after=after["events"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo))
    from continuum_next import __file__ as code

    require(Path(code).resolve().parent == repo / "continuum_next", "wrong project import")
    report = dict(schema="cn.ops-scale/1", python=sys.version, sqlite=sqlite3.sqlite_version,
                  system=platform.platform(), cpu_count=os.cpu_count(), processor=platform.processor(),
                  driver_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), source=fingerprint(repo),
                  cold=COLD, warm=WARM, race_rounds=ROUNDS, series=[])
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        try:
            for size in SIZES:
                with tempfile.TemporaryDirectory() as work:
                    report["series"].append(measure(Path(work) / "scale.db", size))
                print("measured", size, flush=True)
            require(report["source"] == fingerprint(repo), "source changed during run")
            report["complete"] = True
        finally:
            json.dump(report, out, ensure_ascii=False, indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
