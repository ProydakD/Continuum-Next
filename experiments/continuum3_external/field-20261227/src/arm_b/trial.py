"""Предрегистрация пар и неизменяемый журнал попыток. Нет доступа к эталону."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path
from random import Random
from time import perf_counter_ns

from src.paired import unique
from .block import ARMS, run_block
from .clients import canonical, digest

SEED = 27423100
REPEATS = 3
LAB = Path(__file__).resolve().parents[2]
KEY = ("family", "event", "repeat")


def read(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line, object_pairs_hook=unique) for line in stream]


def write(path, records, *, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode, encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(canonical(record) + "\n")


def inputs(record):
    # Не передаём ни номера целей, ни описания изменений, ни результаты других дорожек.
    if {"oracle", "clients", "before", "after", "answer", "key"} & record.keys():
        raise ValueError("answer field in input")
    return {key: record[key] for key in ("family", "event", "split", "old_sha", "new_sha", "inputs")}


def records(split):
    from src.sources.provider import events
    out = {}
    for entry in events(split):
        row = inputs(entry)
        key = (row["family"], row["event"])
        if key in out or row["split"] != split or len(row["inputs"]) != 4:
            raise ValueError("duplicate or invalid event")
        out[key] = row
    if not out:
        raise ValueError("empty split")
    return out


def assignments(split, cases):
    rng = Random(SEED)
    groups = [(family, event, cache) for family, event in sorted(cases) for cache in ("cold", "warm")]
    rng.shuffle(groups)
    plan = []
    for family, event, cache in groups:
        order = list(ARMS)
        for rep in range(1, REPEATS + 1):
            if rep % 2:
                rng.shuffle(order)
            else:
                order.reverse()
            repeat = f"{cache}-{rep}"
            block = dict(family=family, event=event, repeat=repeat)
            for position, arm in enumerate(order):
                uid = digest(["B", split, block, arm])[:24]
                plan.append(dict(track="B", **block, arm=arm, split=split, session_id=uid, cache=cache,
                                 position=position, input_hash=digest(cases[family, event]),
                                 oracle_ref=f"corpus/oracle/{split}/b_key.jsonl#{family}/{event}",
                                 raw_ref=f"raw/{split}_b/attempts.jsonl#{uid}"))
    return plan


def plan_paths(split, arm=None):
    suffix = f"-{arm}-pairs" if arm else ""
    return LAB / "registration" / f"B-{split}{suffix}.jsonl"


def plan(split):
    rows = assignments(split, records(split))
    write(plan_paths(split), rows, mode="x")
    pairs = [{key: row[key] for key in KEY} for row in rows if row["arm"] == "joint"]
    for arm in ARMS:
        if arm != "joint":
            write(plan_paths(split, arm), pairs, mode="x")
    print(f"B {split}: {len(rows)} assignments; {len(pairs)} blocks; seed={SEED}")


def validate_attempts(planned, attempts):
    by_id = {row["session_id"]: row for row in planned}
    if len(by_id) != len(planned):
        raise ValueError("duplicate assignment")
    result = defaultdict(list)
    for row in attempts:
        uid = row["session_id"]
        if uid not in by_id or any(row.get(k) != v for k, v in by_id[uid].items()):
            raise ValueError("unknown or altered assignment")
        previous = result[uid]
        if len(previous) >= 2 or (previous and previous[-1]["status"] == "ok") or row["attempt"] != len(previous) + 1:
            raise ValueError("duplicate/replaced attempt")
        if row["status"] not in {"ok", "failed", "interrupted"}:
            raise ValueError("unknown status")
        elapsed = row["metrics"]["elapsed_ms"]
        if row["status"] != "interrupted" and not (isfinite(elapsed) and elapsed > 0):
            raise ValueError("nonpositive cost")
        result[uid].append(row)
    return result


def noise(cases, folder, phase):
    """Локальный шум до и после опыта: по одному событию каждой семьи, два равных блока."""
    from src.sources.provider import observe, reset
    representatives = {}
    for key in sorted(cases):
        representatives.setdefault(key[0], cases[key])
    for family, record in representatives.items():
        for state in ("warm", "cold"):
            for repetition in (1, 2):
                reset()
                if state == "warm":
                    observe(record, "before")
                    observe(record, "after")
                _, metrics = run_block(record, "full", observe, folder)
                write(folder / "noise.jsonl",
                      [dict(phase=phase, family=family, event=record["event"], cache=state,
                            repeat=repetition, metrics=metrics)], mode="a")


def launch(split, *, resume=False):
    from src.sources.provider import observe, reset
    cases = records(split)
    rows = read(plan_paths(split))
    if rows != assignments(split, cases):
        raise ValueError("registration differs from input")
    folder = LAB / "raw" / (split + "_b")
    folder.mkdir(parents=True, exist_ok=True)
    log, starts = folder / "attempts.jsonl", folder / "starts.jsonl"
    if not resume and (log.exists() or starts.exists()):
        raise FileExistsError("use --resume, not replacement")
    history = validate_attempts(rows, read(log) if log.exists() else [])
    started = read(starts) if starts.exists() else []
    tokens = {(item["session_id"], item["attempt"]) for item in started}
    if len(tokens) != len(started):
        raise ValueError("duplicate starts")
    if not started:
        noise(cases, folder, "pre")
    blocked = 0
    for row in rows:
        record = cases[row["family"], row["event"]]
        uid = row["session_id"]
        previous = history[uid]
        while len(previous) < 2 and (not previous or previous[-1]["status"] != "ok"):
            index = len(previous) + 1
            base = dict(**row, attempt=index)
            if (uid, index) in tokens:
                attempt = dict(**base, status="interrupted", metrics=dict(elapsed_ms=None),
                               error="lost_completion")
            else:
                start = dict(session_id=uid, attempt=index, utc=datetime.now(timezone.utc).isoformat())
                write(starts, [start], mode="a")
                setup = perf_counter_ns()
                try:
                    reset()
                    if row["cache"] == "warm":
                        for side in ("before", "after"):
                            observe(record, side)
                    cache_ms = (perf_counter_ns() - setup) / 1e6
                    evidence, metrics = run_block(record, row["arm"], observe, folder,
                                                  technical_retry=index > 1)
                    attempt = dict(**base, status="ok", evidence=evidence,
                                   metrics=dict(**metrics, cache_setup_ms=cache_ms))
                except Exception as exc:
                    # Граница запуска: учитываем даже неудачный разогрев и не прячем повторы.
                    elapsed = (perf_counter_ns() - setup) / 1e6
                    attempt = dict(**base, status="failed", error=type(exc).__name__,
                                   metrics=dict(elapsed_ms=elapsed))
            write(log, [attempt], mode="a")
            previous.append(attempt)
        blocked += previous[-1]["status"] != "ok" or previous[0]["status"] == "interrupted"
    if len(started) < len(rows):
        noise(cases, folder, "post")
    reset()
    print(f"B {split}: {len(rows)} assignments; {blocked} blocked")
    if blocked:
        raise SystemExit(2)
