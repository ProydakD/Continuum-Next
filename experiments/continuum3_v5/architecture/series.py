"""Парные исполнения, проверка назначений и проекция для независимого анализа."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from statistics import median

from .reference import canonical, digest, expected
from .run import CLOCK, chunks, durability, measure, write_json
from .workloads import check_lock, REPEATS


def effect(pairs):
    return -math.expm1(sum(math.log(a / b) for a, b in pairs) / len(pairs))


def check_segments(row, result):
    elapsed = 0
    seen = {}
    for i, (part, segment) in enumerate(zip(chunks(row["commands"]), result["segments"], strict=True)):
        if Counter(c["op"] for c in part) != segment["count"] or len(part) != len(segment["nanos"]):
            raise ValueError("unaccounted operation")
        for command in part:
            if "id" in command:
                seen.setdefault(command["id"], len(seen) + 1)
        if result["branch"] == "FULL":
            native = segment["native"]
            if (native["version"] != "2.7.2" or native["default_sync"] != 2 or native["journal_mode"] != "wal"
                    or [(r["id"], r["rev"]) for r in segment["mapping"]] != list(seen.items())):
                raise ValueError("native version, durability or mapping mismatch")
        if segment["elapsed_ns"] < segment["open_ns"] + segment["close_ns"] + sum(segment["nanos"]):
            raise ValueError("overlapping clocks")
        elapsed += segment["elapsed_ns"] + (segment["startup_ns"] if i else 0)
    if elapsed != result["elapsed_ns"]:
        raise ValueError("unbound time")


def aggregate(rows, pairs, runs):
    assignments = {(pair["project"], pair["repeat"], branch) for pair in pairs for branch in pair["order"]}
    groups = defaultdict(list)
    for result in runs:
        key = result["project"], result["repeat"], result["branch"]
        if key not in assignments:
            raise ValueError(f"unassigned or duplicate run {key}")
        assignments.remove(key)
        groups[result["project"], result["branch"]].append(result)
    if assignments:
        raise ValueError("unaccounted run")
    for row in rows:
        n = row["operations"]
        unit = dict(metric="V", project=row["project"], candidate="FULL", baseline="SQL", n=n * REPEATS)
        for side, branch in (("a", "FULL"), ("b", "SQL")):
            times = []
            lost = Counter()
            for result in groups[row["project"], branch]:
                if result["input_sha256"] != row["input_sha256"]:
                    raise ValueError("different flow")
                if result["failure"]:
                    lost[result["failure"].get("code", "mismatch")] += n
                    continue
                check_segments(row, result)
                if (result["reply_sha256"] != row["reference_sha256"]
                        or result["step_sha256"] != row["step_sha256"]
                        or result["answers"] + len(result["segments"]) - 1 != n
                        or result["elapsed_ns"] <= 0):
                    raise ValueError("answer count, time or digest")
                times.append(result["elapsed_ns"])
            if lost:
                unit[side] = unit[side + "_sum"] = None
                unit[side + "_done"] = len(times) * n
                unit[side + "_missing"] = dict(lost)
            else:
                unit[side] = median(times) / (n * 1_000_000)
                unit[side + "_sum"] = sum(times) / 1_000_000
        yield unit


def distribution(values):
    ordered = sorted(values)
    return dict(n=len(values), median=median(values), p95=ordered[math.ceil(0.95 * len(values)) - 1],
                total=sum(values))


def describe(rows, runs, stats):
    series = {}
    commands = {r["project"]: list(chunks(r["commands"])) for r in rows}
    for branch in ("FULL", "SQL"):
        ops = defaultdict(list)
        counts, calls, writes, methods = (Counter() for _ in range(4))
        store_ns, adapter_ns, physical, logical = 0, 0, 0, 0
        sizes = defaultdict(list)
        for result in runs:
            if result["branch"] != branch or result["failure"]:
                continue
            segments = result["segments"]
            sizes["cpu_ns"].append(result["cpu_ns"])
            sizes["elapsed_ns"].append(result["elapsed_ns"])
            sizes["peak_rss_bytes"].append(max(s["peak_rss_bytes"] for s in segments))
            sizes["max_live_bytes_at_segment_ends"].append(max(sum(s["live_bytes"].values()) for s in segments))
            sizes["closed_bytes"].append(sum(segments[-1]["closed_bytes"].values()))
            if result["physical"]["index_bytes"] is not None:
                sizes["index_bytes"].append(result["physical"]["index_bytes"])
            parts = commands[result["project"]]
            for i, (segment, batch) in enumerate(zip(segments, parts, strict=True)):
                ops["recovery" if i else "open"].append(segment["open_ns"])
                ops["restart_python" if i else "initial_python"].append(segment["startup_ns"])
                ops["close"].append(segment["close_ns"])
                for c, ns in zip(batch, segment["nanos"], strict=True):
                    ops[c["op"]].append(ns)
                counts.update(segment["count"])
                if native := segment.get("native"):
                    calls.update(native["calls"])
                    writes.update(native["writes"])
                    methods.update(native["method_ns"])
                    store_ns += native["store_ns"]
                    adapter_ns += native["adapter_ns"]
            fresh = len({c["id"] for batch in parts for c in batch if "id" in c})
            logical += fresh
            physical += segments[-1]["native"]["physical_events"] if branch == "FULL" else fresh
        series[branch] = dict(metrics={k: distribution(v) for k, v in sizes.items()},
                              durations_ns={k: distribution(v) for k, v in ops.items()},
                              requests=counts, physical_events=physical, logical_events=logical,
                              calls=calls, method_ns=methods, writes=writes, store_ns=store_ns, adapter_ns=adapter_ns,
                              adapter_share=adapter_ns / (store_ns + adapter_ns) if store_ns + adapter_ns else None)
    profiles = {row["project"]: row["profile"] for row in rows}
    paired = defaultdict(list)
    for row in stats:
        for label in ["all", *profiles[row["project"]]]:
            paired[str(label)].append((row["a"], row["b"]))
    return dict(branches=series, relative_savings={
        key: dict(n=len(values), effect=effect(values) if all(a and b for a, b in values) else None)
        for key, values in paired.items()})


def analyze(output, rows, pairs):
    runs = [json.loads(line) for line in (output / "runs.jsonl").read_bytes().splitlines()]
    stats = list(aggregate(rows, pairs, runs))
    with (output / "stats.jsonl").open("xb") as file:
        for unit in stats:
            file.write(canonical(unit) + b"\n")
    summary = describe(rows, runs, stats)
    write_json(output / "summary.json", summary)
    print(summary["relative_savings"], flush=True)
    return summary


def execute(output, folder, lock):
    rows, pairs = check_lock(folder, lock)
    durability(output)
    start = CLOCK()
    jobs = {}
    for row in rows:
        oracle = expected(row["commands"])
        if digest(oracle) != row["reference_sha256"] or [digest(x) for x in oracle] != row["step_sha256"]:
            raise ValueError("reference mismatch")
        jobs[row["project"]] = row, oracle
    write_json(output / "gate.json", dict(lock=lock, projects=len(jobs), reference_ns=CLOCK() - start))
    with (output / "runs.jsonl").open("xb") as file:
        for i, pair in enumerate(pairs, 1):
            project, repeat = pair["project"], pair["repeat"]
            row, oracle = jobs[project]
            for branch in pair["order"]:
                started = datetime.now(timezone.utc).isoformat()
                try:
                    result = measure(branch, row["commands"], oracle)
                except (ValueError, RuntimeError, OSError) as exc:
                    # Подтверждение целого потока — неделимая единица таймера.
                    result = dict(branch=branch, failure=dict(code="execution", detail=str(exc)))
                result.update(project=project, repeat=repeat, input_sha256=row["input_sha256"],
                              lock=lock, started=started, finished=datetime.now(timezone.utc).isoformat())
                file.write(canonical(result) + b"\n")
                file.flush()
                print(f"{i}/{len(pairs)} {project} {repeat} {branch}: "
                      f"{'FAIL' if result['failure'] else result['elapsed_ns']}", flush=True)
    summary = analyze(output, rows, pairs)
    if summary["relative_savings"]["all"]["effect"] is None:
        raise SystemExit(2)
