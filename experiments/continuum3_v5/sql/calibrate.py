"""Открытая калибровка SQL на доступных обеим ветвям потоках Journal/1.

Эти панели не являются закрытыми назначениями, независимой истиной или замером
преимущества над FULL. Настройки выбираются только по dev, check не переобучает.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import random
import sqlite3
import statistics
import tempfile
import time

from . import Journal


SIZES = (128, 512, 4096)
SEED = 272005
VARIANTS = ((0, 1000), (128, 1000), (512, 1000), (128, 4096), (512, 4096))


def _json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def panel(size: int, split: str) -> list[dict]:
    """Ровно size логических записей; хранение и выдача выполняются в порядке строк."""
    if size not in SIZES or split not in ("dev", "check"):
        raise ValueError("open calibration only")
    rng = random.Random(SEED + size + int(split == "check"))
    commands = []
    step = {"dev": 11, "check": 7}[split]
    width = {"dev": 192, "check": 144}[split]
    coordinates = {"scope": "s0", "version": "v1", "conditions": "prod"}
    titles = []
    roots = []
    for rev in range(1, size + 1):
        slot = (rev - 1) % width
        if slot == 0:
            coordinates = coordinates | {"scope": f"s{rev // width}"}
            titles = []
            roots = []
        if slot % step == step - 1:
            commands.append({"op": "withdraw", "id": f"w{rev}", "target": roots.pop(0),
                             "reason": "new source revision"})
        else:
            if slot % step in (0, 1):
                key = f"root{slot // step}"
                requires = []
                if slot % step == 0:
                    roots.append(f"e{rev}")
            else:
                key = f"k{slot}"
                if split == "dev":
                    # Длинная цепочка с поперечными связями и частыми общими основаниями.
                    requires = [titles[-1]]
                    if slot % step == 2 and len(titles) >= 3:
                        requires.append(titles[-3])
                else:
                    # Другой профиль: ветвление, слияние, чаще отзыв.
                    requires = rng.sample(titles, k=min(2, len(titles)))
            event = {"op": "put", "id": f"e{rev}", "key": key, **coordinates,
                     "source": f"probe{slot % 5}", "source_version": f"r{rev}",
                     "payload": {"reading": rng.randrange(100), "code": "x" * (rev % 23)}}
            if requires:
                event["requires"] = requires
            commands.append(event)
            if not titles or titles[-1] != key:
                titles.append(key)
        if rev % 4 == 0:
            keys = [titles[-1], rng.choice(titles)]
            commands.append({"op": "select", **coordinates, "keys": keys})
            if size != 512:
                commands.append({"op": "select", **coordinates, "keys": keys})
        if rev % 37 == 0:
            commands.append({"op": "select", **coordinates, "keys": [titles[0]], "at": rev - 1})
            commands.append({"op": "impact", "scope": coordinates["scope"], "key": titles[0]})
        if rev % 64 == 0:
            commands.append({"op": "facts", **coordinates, "source": "probe2"})
            commands.append({"op": "changes", "after": rev - 63, "limit": 20})
            commands.append({"op": "changes", "after": rev - 43, "at": rev, "limit": 20})
        if rev == size // 2:
            commands.append({"op": "reopen"})
            commands.append({"op": "changes", "cursor": rev - 1})
    commands.append({"op": "audit"})
    return commands


def _measure(commands: list[dict], path: Path, cache: int, wal_pages: int) -> dict:
    class Variant(Journal):
        _cache_limit = cache
        _wal_pages = wal_pages

    replies = []
    cpu_start = time.process_time_ns()
    start = time.perf_counter_ns()
    journal = Variant(path)
    try:
        for command in commands:
            op = command["op"]
            if op == "reopen":
                journal.close()
                journal = Variant(path)
            elif op in ("put", "withdraw"):
                replies.append(journal.apply(command))
            else:
                replies.append(journal.query(command))
    finally:
        journal.close()
    elapsed = time.perf_counter_ns() - start
    cpu = time.process_time_ns() - cpu_start
    return {"cache": cache, "wal_pages": wal_pages, "elapsed_ns": elapsed, "cpu_ns": cpu,
            "closed_db_bytes": path.stat().st_size,
            "replies_sha256": sha256(_json(replies).encode()).hexdigest()}


def _choose(runs: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for result in runs:
        groups[result["cache"], result["wal_pages"], result["size"]].append(result["elapsed_ns"])
    ranking = []
    for cache, wal_pages in sorted({(x[0], x[1]) for x in groups}):
        medians = [statistics.median(groups[cache, wal_pages, n]) for n in SIZES]
        cost = statistics.geometric_mean([total / n for total, n in zip(medians, SIZES)])
        ranking.append({"cache": cache, "wal_pages": wal_pages, "median_ns": medians,
                        "geomean_ns_per_write_in_flow": cost})
    return sorted(ranking, key=lambda x: x["geomean_ns_per_write_in_flow"])


def run(output: Path, split: str, repeats: int) -> dict:
    if split not in ("dev", "check") or repeats <= 0:
        raise ValueError("invalid calibration")
    output.mkdir(parents=True, exist_ok=True)
    schedule = {}
    manifest = {}
    for size in SIZES:
        commands = panel(size, split)
        schedule[size] = commands
        encoded = "".join(_json(c) + "\n" for c in commands).encode()
        with (output / f"{split}-{size}.jsonl").open("xb") as file:
            file.write(encoded)
        manifest[size] = {"sha256": sha256(encoded).hexdigest(),
                          "ops": Counter(c["op"] for c in commands)}
    runs = []
    started = datetime.now(timezone.utc).isoformat()
    rng = random.Random(SEED)
    variants = list(VARIANTS if split == "dev" else [(Journal._cache_limit, Journal._wal_pages)])
    for repeat in range(repeats):
        sizes = list(SIZES)
        rng.shuffle(sizes)
        for size in sizes:
            rng.shuffle(variants)
            for cache, wal_pages in variants:
                with tempfile.TemporaryDirectory(dir=output) as temp:
                    result = _measure(schedule[size], Path(temp) / "panel.db", cache, wal_pages)
                runs.append({"size": size, "repeat": repeat + 1, **result})
    report = {"started": started, "finished": datetime.now(timezone.utc).isoformat(),
              "split": split, "seed": SEED, "repeats": repeats, "panels": manifest,
              "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
              "os": platform.platform(), "synchronous": "FULL", "journal_mode": "WAL",
              "runs": runs, "ranking": _choose(runs)}
    with (output / f"{split}-calibration.json").open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    for size in SIZES:
        if len({r["replies_sha256"] for r in runs if r["size"] == size}) != 1:
            raise RuntimeError(f"inconsistent projection: {size}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=("dev", "check"), required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    print(_json(run(args.output, args.split, args.repeats)["ranking"]))
