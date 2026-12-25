"""Автономные таблицы и график по сохранённым первичным записям. Docker и wheel не нужны."""

import argparse
import csv
import json
import math
from pathlib import Path

from .reference import canonical, digest, expected
from .run import write_json
from .series import aggregate, describe
from .workloads import check_lock


def load(path):
    return json.loads(path.read_bytes())


def save_table(path, rows):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calibration(folder):
    for size in (128, 512, 4096):
        panel = load(folder / f"cal-{size}.json")
        for branch in ("FULL", "SQL"):
            row = load(folder / f"cal-{size}-{branch}.json")
            if row["reply_sha256"] != panel["oracle_sha256"] or row["failure"]:
                raise ValueError("different reply from calibration oracle")
            segments = row["segments"]
            native = [s.get("native", {}) for s in segments]
            writes = native[-1].get("physical_events", size)
            adapter = sum(s.get("adapter_ns", 0) for s in native)
            total = sum(s.get("elapsed_ns", 0) for s in native)
            yield dict(writes=size, branch=branch, answers=row["answers"],
                       wall_s=row["elapsed_ns"] / 1e9, cpu_s=row["cpu_ns"] / 1e9,
                       peak_rss_bytes=max(s["peak_rss_bytes"] for s in segments),
                       max_live_bytes=max(sum(s["live_bytes"].values()) for s in segments),
                       closed_bytes=sum(segments[-1]["closed_bytes"].values()),
                       index_bytes=row["physical"]["index_bytes"], physical_events=writes,
                       adapter_share=(adapter / total) if total else None,
                       verifier_s=row["verifier_ns"] / 1e9, oracle_s=panel["oracle_ns"] / 1e9)


def scale(path, rows):
    lo = math.floor(math.log10(min(r["wall_s"] for r in rows)))
    hi = math.ceil(math.log10(max(r["wall_s"] for r in rows))) + 0.1

    def y(value):
        return 320 - (math.log10(value) - lo) * 255 / (hi - lo)

    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="720" height="390" viewBox="0 0 720 390">',
           '<rect width="720" height="390" fill="white"/>',
           '<g font-family="sans-serif" font-size="15" fill="#192d3d">',
           '<text x="44" y="27">V · открытая калибровка · полное время, с (логарифмическая шкала)</text>']
    for power in range(lo, math.floor(hi) + 1):
        a = y(10 ** power)
        svg += [f'<text x="75" y="{a+5}" text-anchor="end">{10 ** power:g}</text>',
                f'<path d="M88,{a}H660" stroke="#bcc8cf"/>']
    for branch, color, side in (("FULL", "#004e88", -10), ("SQL", "#aa4513", 21)):
        points = []
        for row in rows:
            if row["branch"] != branch:
                continue
            x = 130 + math.log2(row["writes"] / 128) * 94
            a = y(row["wall_s"])
            points.append(f"{x},{a}")
            svg += [f'<circle cx="{x}" cy="{a}" r="5" fill="{color}"/>',
                    f'<text x="{x}" y="{a+side}" text-anchor="middle" fill="{color}">'
                    f'{branch} {row["wall_s"]:.2f}</text>']
            if branch == "FULL":
                svg.append(f'<text x="{x}" y="366" text-anchor="middle">{row["writes"]} событий</text>')
        svg.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="2"/>')
    svg.append("</g></svg>")
    with path.open("x", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(svg) + "\n")


def audit(plan, folder, lock):
    rows, pairs = check_lock(plan, lock)
    if load(folder / "gate.json")["lock"] != lock:
        raise ValueError("gate mismatch")
    for row in rows:
        replies = expected(row["commands"])
        if [digest(r) for r in replies] != row["step_sha256"] or digest(replies) != row["reference_sha256"]:
            raise ValueError("reference mismatch")
    runs = [json.loads(s) for s in (folder / "runs.jsonl").read_bytes().splitlines()]
    if any(r["lock"] != lock for r in runs):
        raise ValueError("run lock")
    stats = list(aggregate(rows, pairs, runs))
    recorded = [json.loads(s) for s in (folder / "stats.jsonl").read_bytes().splitlines()]
    if canonical(stats) != canonical(recorded):
        raise ValueError("stats mismatch")
    summary = describe(rows, runs, stats)
    if canonical(summary) != canonical(load(folder / "summary.json")):
        raise ValueError("summary mismatch")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calibration", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--lock")
    args = parser.parse_args()
    args.output.mkdir()
    rows = list(calibration(args.calibration))
    save_table(args.output / "scale.csv", rows)
    scale(args.output / "scale.svg", rows)
    if args.run:
        summary = audit(args.plan, args.run, args.lock)
        write_json(args.output / "recomputed.json", summary)
        latencies = [dict(branch=branch, operation=name, **dist)
                     for branch, series in summary["branches"].items()
                     for name, dist in series["durations_ns"].items()]
        if latencies:
            save_table(args.output / "latencies-ns.csv", latencies)


if __name__ == "__main__":
    main()
