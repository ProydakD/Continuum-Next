"""Разведочный анализ целых пар Transfer6. Не вычисляет допуск к внедрению."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path


# Только автономные серии и только их публичные экспорты.
SERIES = {
    "I": ("provenance", "TRACE", "BASE_I"),
    "II": ("performance", "OPT", "FULL"),
    "III": ("migrations", "MIGRATE", "BASE_III"),
    "V": ("retrieval", "FULL", "SQL"),
}


def parse(body):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate key")
        return obj

    return json.loads(body.decode("utf-8"), object_pairs_hook=unique)


def checked_bytes(path, expected):
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != expected.lower():
        raise ValueError(f"sha256 mismatch: {path.name}")
    return body


def check_panel(series, roster, lines):
    if not isinstance(roster, dict) or set(roster) != {series}:
        raise ValueError("unexpected series")
    ids = roster[series]
    if not isinstance(ids, list) or not ids or not all(
        isinstance(p, str) and p.strip() == p and p for p in ids
    ) or len(set(ids)) != len(ids):
        raise ValueError("invalid project IDs")
    panels = {series: {}, series + "_guard": {}}
    expected = {(m, p) for m in panels for p in ids}
    fields = {"metric", "project", "candidate", "reference", "a", "b", "violations"}
    for line, raw in enumerate(lines, start=1):
        row = parse(raw)
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError(f"columns at {line}")
        key = row["metric"], row["project"]
        if key not in expected:
            raise ValueError(f"unexpected or duplicate pair at {line}")
        expected.remove(key)
        if (row["candidate"], row["reference"]) != SERIES[series][1:]:
            raise ValueError(f"contrast at {line}")
        if type(row["violations"]) is not int or row["violations"] < 0:
            raise ValueError(f"violations at {line}")
        for value in (row["a"], row["b"]):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"number at {line}")
            if not (0 <= value <= 1 if series in ("I", "V") else value > 0):
                raise ValueError(f"domain at {line}")
        panels[row["metric"]][row["project"]] = dict(row, line=line)
    if expected:
        raise ValueError(f"missing {len(expected)} pairs")
    return panels


def effect(series, rows):
    if series == "II":
        return 1 - math.exp(statistics.fmean(math.log(r["a"]) - math.log(r["b"]) for r in rows))
    if series == "III":
        return 1 - math.fsum(r["a"] for r in rows) / math.fsum(r["b"] for r in rows)
    return statistics.fmean(r["a"] - r["b"] for r in rows)


def losses(series, panel):
    rows = [panel[p] for p in sorted(panel)]
    direction = 1 if series in ("I", "V") else -1
    margin = [direction * (r["a"] - r["b"]) for r in rows]
    result = {
        "projects": len(rows),
        "wins": sum(x > 0 for x in margin),
        "ties": margin.count(0),
        "losses": sum(x < 0 for x in margin),
        "violations": sum(r["violations"] for r in rows),
        "first_loss": next((r for r, x in zip(rows, margin) if x < 0), None),
        "first_win": next((r for r, x in zip(rows, margin) if x > 0), None),
        "effect": effect(series, rows),
        "leave_project_out": None,
    }
    if len(rows) > 1:
        omitted = [
            {"without": row["project"], "effect": effect(series, rows[:i] + rows[i + 1:])}
            for i, row in enumerate(rows)
        ]
        result["leave_project_out"] = {
            "min": min(omitted, key=lambda x: x["effect"]),
            "max": max(omitted, key=lambda x: x["effect"]),
        }
    if series in ("I", "V"):
        result["optimistic_gain_if_all_correct"] = statistics.fmean(1 - r["b"] for r in rows)
    return result


def break_even(panels):
    # Экономия в единицах цены, а не смесь процентов.
    main, local = [
        statistics.fmean(row["b"] - row["a"] for row in panels[key].values())
        for key in ("III", "III_guard")
    ]
    root = None
    if main != local and min(main, local) <= 0 <= max(main, local):
        root = local / (local - main)
    return {
        "main_price_saved": main,
        "local_price_saved": local,
        "break_even_main_share": root,
        "all_shares_tied": main == local == 0,
    }


def critique(snapshot, digest):
    files = parse(checked_bytes(snapshot, digest))["files"]
    if not isinstance(files, dict):
        raise ValueError("invalid manifest")
    report = {
        "snapshot_sha256": digest.lower(),
        "scope": "exploratory_public_panels_only",
        "inputs": {},
        "series": {},
    }
    series_by_id = {}
    for series, (role, _, _) in SERIES.items():
        paths = [f"roles/{role}/{name}" for name in ("roster.json", "rows.jsonl")]
        if not any(path in files for path in paths):
            report["series"][series] = {"status": "no_panel_export"}
            continue
        if not all(path in files for path in paths):
            raise ValueError(f"incomplete panel export for {series}")
        roster, rows = [checked_bytes(snapshot.parent / path, files[path]) for path in paths]
        report["inputs"].update({path: files[path] for path in paths})
        panels = check_panel(series, parse(roster), rows.splitlines())
        report["series"][series] = {
            "status": "descriptive_only",
            "panels": {name: losses(series, panel) for name, panel in panels.items()},
        }
        if series == "III":
            report["series"][series]["mixture"] = break_even(panels)
        for project in panels[series]:
            series_by_id.setdefault(project, []).append(series)
    report["shared_project_labels"] = {p: s for p, s in series_by_id.items() if len(s) > 1}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", type=Path, required=True, help="Новый каталог результатов")
    args = parser.parse_args()
    output = json.dumps(
        critique(args.snapshot, args.sha256),
        sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "counterexamples.json").open("xb") as target:
        target.write(output)
    print(hashlib.sha256(output).hexdigest(), target.name)
