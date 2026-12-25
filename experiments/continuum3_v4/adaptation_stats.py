"""IV. Развёртка первичных квитанций без доступа к генератору и эталону."""
from collections import Counter, defaultdict
import csv
from pathlib import Path
from statistics import mean

from .adaptation import BASELINE, load_project
from .adaptation_policy import CELLS, POLICIES
from .evidence import require, save


FACTORS = ("rule", "frequency", "price")


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _until_proof(rows, start, cause=None):
    """Считаем все пробы той же области, включая последнюю успешную."""
    paid = 0
    for row in rows:
        if row.step < start:
            continue
        paid += row.counts["probes"]
        if row.counts["solved"] and (cause is None or cause == row.cause):
            return {"proved_at": row.step, "probes_to_proof": paid, "censored_probes": None}
    return {"proved_at": None, "probes_to_proof": None, "censored_probes": paid}


def _signals(rows, s, cell, area):
    """Цена предъявлена до задачи; сверка и вызванные ею события — после."""
    for index, signal in enumerate(FACTORS):
        active = area == 0 and cell[index] == "1"
        alerts = [r for r in rows if signal in r.alerts]
        before = sum(r.step < s for r in alerts)
        after = [r for r in alerts if r.step >= s]
        first = after[0].step if active and after else None
        missed = active and (not first or first >= s + 64)
        restored = None if first is None else first + int(signal != "price")
        proof = _until_proof(rows, restored) if restored else {
            "proved_at": None, "probes_to_proof": None, "censored_probes": None}
        yield dict(signal=signal, changed=int(active), alerts=len(alerts),
                   false_before=before, false_absent_after=len(after) if not active else 0,
                   false_absent_total=len(alerts) if not active else 0,
                   false_total=before if active else len(alerts),
                   misses=int(missed), alert_at=first,
                   delay=None if missed or not first else first - s,
                   window_alerts=sum(s <= a.step < s + 64 for a in alerts),
                   late=int(missed and first is not None), undetected_end=int(active and not first),
                   no_proof_end=int(active and proof["proved_at"] is None), **proof)


def _recoveries(rows, s, cell, area):
    for row in rows:
        for signal in row.alerts:
            matches = area == 0 and cell[FACTORS.index(signal)] == "1" and row.step >= s
            start = row.step + int(signal != "price")
            cause = row.cause if signal == "rule" else None
            specific = _until_proof(rows, start, cause) if cause is not None else {}
            yield dict(signal=signal, task=row.task, step=row.step, after_change=int(matches),
                       **_until_proof(rows, start), rule_cause=cause,
                       same_cause_proved_at=specific.get("proved_at"),
                       same_cause_probes=specific.get("probes_to_proof"),
                       same_cause_censored=specific.get("censored_probes"))


def _distribution(values):
    numbers = sorted(v for v in values if v is not None)
    return {"observed": len(numbers), "mean": mean(numbers) if numbers else None,
            "histogram": {str(k): v for k, v in Counter(numbers).items()}}


def _alarm_totals(rows):
    stats = {k: sum(row[k] for row in rows) for k in (
        "changed", "alerts", "false_before", "false_absent_after", "false_absent_total", "false_total",
        "misses", "late", "undetected_end", "no_proof_end")}
    stats["series"] = len(rows)
    stats["delay"] = _distribution(row["delay"] for row in rows)
    stats["probes_to_proof"] = _distribution(row["probes_to_proof"] for row in rows)
    return stats


def _mask(step, cell, s):
    yield "all"
    if s <= step.step < s + 64:
        if step.area:
            yield "other_area"
        else:
            yield "stable" if cell == "000" else "changed"
            yield cell


def _pair_counts(pairs, traces, s):
    for name in POLICIES[:-1]:
        for cell in CELLS:
            for a, b in zip(traces["ADAPT", cell], traces[name, cell], strict=True):
                sa, sb = a.counts["solved"], b.counts["solved"]
                for key in _mask(a, cell, s):
                    pair = pairs[name][key]
                    pair.update(wins=int(sa > sb), losses=int(sa < sb), ties=int(sa == sb),
                                both=sa * sb, adapt_solved=sa, base_solved=sb, assignments=1,
                                adapt_cost=a.counts["cost"], base_cost=b.counts["cost"],
                                adapt_both_cost=a.counts["cost"] * sa * sb,
                                base_both_cost=b.counts["cost"] * sa * sb)


def _contrasts(projects):
    comparisons = {}
    for name in POLICIES[:-1]:
        comparisons[name] = {}
        for measure in ("changed", "stable"):
            adaptive = [project["ADAPT"][measure] for project in projects]
            baseline = [project[name][measure] for project in projects]
            diffs = [a - b for a, b in zip(adaptive, baseline, strict=True)]
            comparisons[name][measure] = {
                "adapt": mean(adaptive), "base": mean(baseline), "delta_pp": mean(diffs) * 100,
                "wins": sum(d > 0 for d in diffs), "losses": sum(d < 0 for d in diffs),
                "ties": diffs.count(0), "projects": len(diffs)}
    return comparisons


def summarize(project_dirs: list[Path], out: Path) -> dict:
    require(project_dirs, "no IV projects")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "adaptation-summary.json").exists(), "IV summary already exists")
    scores, ids = [], []
    branches = {k: Counter() for k in POLICIES}
    pairs = {k: defaultdict(Counter) for k in POLICIES[:-1]}
    cells = {k: {c: defaultdict(Counter) for c in CELLS} for k in POLICIES}
    curves = {k: [Counter() for _ in range(128)] for k in POLICIES}
    signals, recoveries, cell_rows, primary = [], [], [], []
    for directory in project_dirs:
        meta, traces, result = load_project(directory)
        project, s = meta["project"], meta["s"]
        require(project not in ids, "duplicate IV project")
        ids.append(project)
        details = result["details"]
        scores.append(details)
        _pair_counts(pairs, traces, s)
        for branch in POLICIES:
            primary.append(dict(project=project, branch=branch, s=s,
                                changed=details[branch]["changed"], stable=details[branch]["stable"],
                                **result["branches"][branch]))
            for cell in CELLS:
                for area in (0, 1):
                    series = [r for r in traces[branch, cell] if r.area == area]
                    totals, window = Counter(), Counter()
                    for row in series:
                        totals.update(row.counts)
                        curves[branch][row.step - 1].update(row.counts)
                        if s <= row.step < s + 64:
                            window.update(row.counts)
                    branches[branch].update(totals)
                    cells[branch][cell][f"full_{area}"].update(totals)
                    cells[branch][cell][f"window_{area}"].update(window)
                    identity = dict(project=project, branch=branch, cell=cell, area=area, s=s)
                    cell_rows.append(dict(identity, **totals, **_until_proof(series, s),
                                          window_solved=window["solved"], window_eligible=window["eligible"],
                                          window_cost=window["cost"]))
                    if branch == "ADAPT":
                        signals.extend(dict(identity, **x) for x in _signals(series, s, cell, area))
                        recoveries.extend(dict(identity, **x) for x in _recoveries(series, s, cell, area))

    cumulative = []
    for branch in POLICIES:
        totals = Counter()
        for step, counts in enumerate(curves[branch], 1):
            totals.update(counts)
            cumulative.append(dict(branch=branch, step=step, **totals))
        require(totals == branches[branch], "inconsistent IV cumulative price")
    summary = {
        "projects": ids, "baseline": BASELINE, "branches": branches, "cells": cells,
        "project_pairs": _contrasts(scores), "task_pairs": pairs,
        "signals": {f"area_{area}": {
            signal: _alarm_totals([r for r in signals if r["area"] == area and r["signal"] == signal])
            for signal in FACTORS} for area in (0, 1)},
        "resources": {"external_requests": 0, "tokens": None, "money": None,
                      "storage_tariff": None, "rebuild_tariff": None},
    }
    for name, rows in (("primary", primary), ("cells", cell_rows), ("signals", signals),
                       ("recovery", recoveries), ("cumulative", cumulative)):
        _csv(out / f"adaptation-{name}.csv", rows)
    save(out / "adaptation-summary.json", summary)
    return summary
