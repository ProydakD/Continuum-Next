"""Локальное испытание на синтетических задачах. Не принимает путь к рабочей БД."""
from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
import tempfile
from contextlib import closing
from hashlib import sha256
from math import ceil
from pathlib import Path
from time import perf_counter_ns

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_next import Store

ROOT = Path(__file__).resolve().parents[1]


def _record(store: Store, source: str, title: str, note: str, workspace: str = "lab", *,
            changed: bool = False, digest: str | None = None) -> tuple[str, list[float]]:
    start = perf_counter_ns()
    key = store.create_task(title, "Сверить основание", "Проверить", workspace, version="v1")["id"]
    created = perf_counter_ns()
    store.claim_task(key, workspace, expected_revision=1)
    claimed = perf_counter_ns()
    entries = [
        {"kind": "claim", "id": "contract", "text": note},
        {"kind": "evidence", "id": "source", "text": "Первая редакция", "claim": "contract",
         "source": source, "stance": "supports", "conditions": "dev",
         **({"sha256": digest} if digest else {"version": "v1"})},
    ]
    if changed:
        entries.append({"kind": "verification", "target": "source", "verdict": "checked",
                        "reason": "Новая редакция", "conditions": "dev", "version": "v2"})
    store.checkpoint_task(key, "Сравнить", "Проверено", workspace, expected_revision=2, entries=entries)
    end = perf_counter_ns()
    return key, [(created - start) / 1e6, (claimed - created) / 1e6, (end - claimed) / 1e6]


def source_rank(cards: list[dict], expected: str, *, for_use: bool = False) -> int | None:
    for rank, card in enumerate(cards, 1):
        for claim in card["claims"]:
            if for_use and claim.get("action") != "use":
                continue
            for obs in claim["evidence"]:
                if obs["source"] == expected and (not for_use or obs["active"] and obs["stance"] == "supports"):
                    return rank
    return None


def rank_metrics(ranks: dict[str, int | None]) -> dict:
    count = len(ranks)
    if not count:
        raise ValueError("the panel needs at least one query")
    hits = [rank for rank in ranks.values() if rank is not None]
    return {"queries": count, "hits_at_1": hits.count(1), "hit_at_1": round(hits.count(1) / count, 4),
            "hits_at_5": len(hits), "hit_at_5": round(len(hits) / count, 4),
            "mrr_at_5": round(sum(1 / rank for rank in hits) / count, 4)}


def quality(work: Path, fixture: str, encoder_dir: Path | None) -> dict:
    sample = json.loads((ROOT / f"examples/{fixture}.json").read_bytes())
    store = Store(work / f"{fixture}.sqlite", actor="study")
    local = set()
    for source, title, note in sample["tasks"]:
        if fixture == "search-transfer":
            key = store.create_task(title, note, "Review")["id"]
            store.claim_task(key, expected_revision=1)
            store.finish_task(key, "Done", expected_revision=2, entries=[
                {"kind": "claim", "id": "policy", "text": "Decision recorded"},
                {"kind": "evidence", "id": "proof", "source": source, "claim": "policy",
                 "stance": "supports", "text": "Internal memo"},
            ])
            local.add(key)
        else:
            local.add(_record(store, source, title, note)[0])
    for query, source in sample["queries"]:
        _record(store, "foreign/" + source, query, query, "other")
    result = {"tasks": len(local), "foreign_tasks": store.audit("other")["tasks"], "modes": {}}
    modes = {"lexical": False, "semantic": True}
    if fixture == "search-cases":
        modes["project"] = json.loads((ROOT / "examples/search-concepts.json").read_bytes())
    if encoder_dir is not None:
        modes["onnx"] = True
    for name, mode in modes.items():
        if name == "onnx":
            store = Store(store.path, encoder_dir=encoder_dir, actor="study")
            anchor = store.audit()
            started = perf_counter_ns()
            result["encoder"] = store.rebuild_index()["encoder"]
            result["encoder"]["reindex_ms"] = round((perf_counter_ns() - started) / 1e6, 3)
            if anchor != store.audit():
                raise ValueError("encoder rebuild altered the journal")
        ranks, usable, leaks, empty = {}, {}, 0, 0
        read_ms = []
        for query, expected in sample["queries"]:
            if query in ranks:
                raise ValueError("duplicate benchmark query")
            started = perf_counter_ns()
            indexed = store.context(query, semantic=mode, limit=5)
            read_ms.append((perf_counter_ns() - started) / 1e6)
            if indexed != store.context(query, semantic=mode, limit=5, full_scan=True):
                raise ValueError(f"search differs from replay: {name} {query}")
            cards = indexed["matches"]
            applied = store.context(query, semantic=mode, limit=5, for_use=True)
            if applied != store.context(query, semantic=mode, limit=5, full_scan=True, for_use=True):
                raise ValueError(f"for_use differs from replay: {name} {query}")
            leaks += len({card["task_id"] for card in cards + applied["matches"]} - local)
            empty += not cards
            ranks[query] = source_rank(cards, expected)
            usable[query] = source_rank(applied["matches"], expected, for_use=True)
        summary = {**rank_metrics(ranks), "empty_queries": empty, "empty_rate": round(empty / len(ranks), 4),
                   "for_use": {**rank_metrics(usable), "source_ranks_in_top_5": usable},
                   "project_errors": leaks, "source_ranks_in_top_5": ranks, "reads": _timings(read_ms)}
        if "unrelated" in sample:
            summary["unrelated_hits"] = {query: len(store.context(query, semantic=mode)["matches"])
                                         for query in sample["unrelated"]}
        result["modes"][name] = summary
    return result


def _timings(samples: list[float]) -> dict:
    times = sorted(samples)
    return {"n": len(times), "p50_ms": round(times[ceil(len(times) * .5) - 1], 3),
            "p95_ms": round(times[ceil(len(times) * .95) - 1], 3)}


def _drop_test_index(path: Path) -> int:
    """Разность занятых страниц в этой синтетической копии, без WAL и freelist."""
    with closing(sqlite3.connect(path)) as db:
        def occupied():
            return db.execute("PRAGMA page_count").fetchone()[0] - db.execute("PRAGMA freelist_count").fetchone()[0]

        before = occupied()
        db.execute("BEGIN IMMEDIATE")
        for table in ("search_terms", "search_snapshots", "search_dirty"):
            db.execute(f"DROP TABLE {table}")
        db.commit()
        return (before - occupied()) * db.execute("PRAGMA page_size").fetchone()[0]


def scale(work: Path, size: int, repeats: int) -> dict:
    store = Store(work / f"scale-{size}.sqlite", actor="study")
    writes, checkpoints = [], []
    for i in range(size):
        _, events = _record(store, f"schema:{i}", f"Контракт module{i}", f"Сервисы проверены, вариант {i}",
                            changed=(i == 0))
        writes.extend(events)
        checkpoints.append(events[-1])
    probes = {"selective": "module0", "broad": "контракт"}
    expected = {name: store.context(query, full_scan=True) for name, query in probes.items()}
    claim = expected["selective"]["matches"][0]["claims"][0]
    if claim["usable"] or claim["state"] != "stale":
        raise ValueError("expected stale evidence in the selective probe")
    reads = {}
    for name, query in probes.items():
        timings = {"index": [], "replay": []}
        for i in range(repeats):
            for full in (i % 2 == 0, i % 2 != 0):
                start = perf_counter_ns()
                got = store.context(query, full_scan=full)
                timings["replay" if full else "index"].append((perf_counter_ns() - start) / 1e6)
                if got != expected[name]:
                    raise ValueError(f"search changed during measurement: {size} {name}")
        reads[name] = {key: _timings(values) for key, values in timings.items()}
    before = store.audit()
    occupied = _drop_test_index(store.path)
    if expected != {name: store.context(query) for name, query in probes.items()}:
        raise ValueError("fallback differs from replay")
    start = perf_counter_ns()
    rebuilt = store.rebuild_index()
    elapsed = (perf_counter_ns() - start) / 1e6
    if expected != {name: store.context(query) for name, query in probes.items()} or store.audit() != before:
        raise ValueError("rebuild changed results or journal")
    return {"tasks": size, "events": before["events"], "terms": rebuilt["terms"], "index_bytes": occupied,
            "all_writes": _timings(writes), "checkpoint_writes": _timings(checkpoints),
            "reads": reads, "rebuild_ms": round(elapsed, 3), "replay_equal": True}


def watch_profile(work: Path, size: int, repeats: int) -> dict:
    """Много клиентов одного контракта: до изменения, пока оно не подтверждено и после записи."""
    data = work / "orders.json"
    data.write_bytes(b'{"quantity":"integer"}')
    digest = sha256(data.read_bytes()).hexdigest()
    watch = work / "watch.json"
    watch.write_text(json.dumps({"workspace": "lab", "sources": [
        {"kind": "file", "path": data.name, "source": "api:orders", "conditions": "dev"}]}), encoding="utf-8")
    store = Store(work / "shared.sqlite", actor="study", watch=watch)
    for i in range(size):
        _record(store, "api:orders", f"Контракт module{i}", f"Вариант {i}", digest=digest)
    result = {"tasks": size, "stages": {}}
    for stage in ("unchanged", "pending", "recorded"):
        if stage == "pending":
            data.write_bytes(b'{"quantity":"string"}')
        expected = store.context("module0", full_scan=True)
        planned = store.scan()
        usable = expected["matches"][0]["claims"][0]["usable"]
        if usable != (stage == "unchanged") or planned["affected_tasks"] != (size if stage == "pending" else 0):
            raise ValueError(f"unexpected contract state: {stage}")
        scans, reads = [], []
        for _ in range(repeats):
            start = perf_counter_ns()
            review = store.scan()
            end = perf_counter_ns()
            current = store.context("module0")
            reads.append((perf_counter_ns() - end) / 1e6)
            scans.append((end - start) / 1e6)
            if review["digest"] != planned["digest"] or current != expected:
                raise ValueError("review or search diverged during measurement")
        result["stages"][stage] = {"affected": planned["affected_tasks"], "usable": usable,
                                   "scan": _timings(scans), "context": _timings(reads), "replay_equal": True}
        if stage == "pending":
            start = perf_counter_ns()
            store.scan(confirm=planned["digest"])
            result["confirm_ms"] = round((perf_counter_ns() - start) / 1e6, 3)
    result["events"] = store.audit()["events"]
    return result


def benchmark(sizes: list[int], repeats: int, encoder_dir: Path | None = None, watch_size: int = 0) -> dict:
    if not 1 <= repeats <= 1000 or sizes != sorted(set(sizes)) or not sizes or sizes[0] < 2 or watch_size < 0:
        raise ValueError("increasing sizes >=2, repeats 1..1000")
    files = ("examples/search-cases.json", "examples/search-concepts.json", "examples/search-transfer.json",
             "continuum_next/search.py", "continuum_next/embeddings.py", "continuum_next/search_index.py",
             "continuum_next/context.py", "continuum_next/impact.py", "continuum_next/watch.py",
             "continuum_next/store.py", "tools/benchmark_search.py")
    with tempfile.TemporaryDirectory() as work:
        return {"schema": "continuum.search-study/1", "mode": "synthetic",
                "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                            "system": platform.system(), "machine": platform.machine()},
                "sha256": {file: sha256((ROOT / file).read_bytes()).hexdigest() for file in files},
                "quality": quality(Path(work), "search-cases", encoder_dir),
                "transfer": quality(Path(work), "search-transfer", encoder_dir),
                "scale": [scale(Path(work), size, repeats) for size in sizes],
                **({"watch": watch_profile(Path(work), watch_size, repeats)} if watch_size else {})}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[32, 128, 512])
    parser.add_argument("--repeats", type=int, default=25)
    parser.add_argument("--watch-size", type=int, default=0, help="Дополнительно измерить один контракт для N задач")
    parser.add_argument("--encoder-dir", type=Path, help="Дополнительно испытать локальную ONNX на размеченных задачах")
    parser.add_argument("--output", type=Path, help="Новый файл JSON вместо stdout")
    args = parser.parse_args()
    if args.output and (args.output.exists() or not args.output.parent.is_dir()):
        parser.error("--output: укажите новый файл в существующем каталоге")
    report = json.dumps(benchmark(args.sizes, args.repeats, args.encoder_dir, args.watch_size),
                        ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(report)
    else:
        sys.stdout.buffer.write(report.encode())
