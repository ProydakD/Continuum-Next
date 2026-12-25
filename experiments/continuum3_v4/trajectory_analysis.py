"""III. Таблицы и графики из первичных записей. Единица сравнения — проект."""

import csv
import json
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

from .memory_journal import canonical
from .trajectory_engine import _switch
from .trajectory_metrics import (BLOCKS, BRANCHES, CHECKPOINTS, HORIZONS, SNAPSHOTS,
                                 STARTS, count, read_rows, summarize)


def _sum(records):
    totals = defaultdict(int)
    for record in records:
        for key, value in record.items():
            totals[key] += value
    return dict(totals)


def _ratio(n, d):
    return n / d if d else None


def _saving(full, base):
    return 1 - full/base if base else None


def _payback(project, base, p):
    return dict(project=project, base=base, first=p["first"], sustained=p["sustained"],
                residual=p["tail"], last32=p["last32"], mutual_n=p["mutual"]["n"],
                mutual_full=p["mutual"]["full"], mutual_base=p["mutual"]["base"])


def _pair(results, base):
    projects = len(results)
    costs = [(r["branches"]["FULL"]["cost"], r["branches"][base]["cost"]) for r in results]
    full, other = (sum(x[i] for x in costs) for i in range(2))
    comparisons = [r["details"]["comparisons"][base] for r in results]
    mutual = _sum(c["mutual"] for c in comparisons)
    rates = {str(s): sum(c["sustained"] is not None and c["sustained"] <= s
                         for c in comparisons) / projects for s in CHECKPOINTS}
    return dict(projects=projects, full=full, base=other, saving=_saving(full, other),
                wins=sum(a < b for a, b in costs), ties=sum(a == b for a, b in costs),
                losses=sum(a > b for a, b in costs), mutual=mutual,
                mutual_saving=_saving(mutual["full"], mutual["base"]), sustained_by=rates,
                ever=sum(c["first"] is not None for c in comparisons),
                last32=sum(c["last32"] for c in comparisons))


def _diagnose(row, source_facts):
    """После опыта. Проверяем, соответствовал ли прогноз оплаченной опоре."""
    task, p = row["input"]["task"], row["proposal"]
    hit = bool(row["checks"][0]["observation"]["value"])
    if p["origin"] == "local":
        return "local_ok" if hit else "local_error"
    if row["branch"] in ("COLD", "NO_TRANSFER"):
        return "disabled"
    scope = row["donor"] or task["source"]
    old = source_facts.get(scope)
    if not old:
        return "source_missing"
    if not p["basis"]:
        return "search_miss"
    if p["basis"]["metadata"]["id"] != old["task"]:
        return "source_stale"
    if p["forecast"] != (_switch(old["input"]["task"]) ^ old["evidence"]["probe"]):
        return "inference_error"
    return "confirmed" if hit else "inapplicable"


def _transfer_log(rows):
    facts = {}
    for r in rows:
        t = r["input"]["task"]
        if r["series"] == "own" and r["branch"] == "FULL" and r["step"] <= 416:
            if t["event"] in ("conflict", "false", "rotate", "reopen"):
                facts.pop(t["scope"], None)
            if r["evidence"]:
                facts[t["scope"]] = r
        if not r["series"].startswith("transfer:"):
            continue
        p = r["proposal"]
        yield dict(project=r["project"], series=r["series"], branch=r["branch"],
                   task=r["task"], step=r["step"], source=t["source"], donor=r["donor"],
                   origin=p["origin"], basis=p["basis"]["metadata"]["id"] if p["basis"] else None,
                   first=p["first"], measured=r["evidence"]["probe"], cost=r["judge"]["cost"],
                   solved=r["judge"]["solved"], diagnosis=_diagnose(r, facts))


def _profile_rows(project, path):
    frames = json.loads((path / "profile.json").read_bytes())["own"]
    for branch in BRANCHES:
        for p in frames[branch]:
            a = p["audit"]
            yield dict(project=project, branch=branch, step=p["step"], physical=a["events"],
                       operations=a["revision"], pages=a["pages"], bytes=a["bytes"],
                       process_peak_rss_bytes=p.get("process_peak_rss_bytes"),
                       projection_bytes=p["projection_bytes"], sqlite_index_bytes=p["sqlite_index_bytes"],
                       elapsed_ms=p["elapsed_ns"]/1e6, flush_ms=p["flush_ns"]/1e6,
                       restart_ms=p["restart_ns"]/1e6, audit_ms=p["audit_ns"]/1e6,
                       **{k+"_ms": v/1e6 for k, v in p["cumulative_ns"].items()})


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _chart(path, title, series, limit):
    # Не рисовать совпадающие кривые одна поверх другой без пояснения.
    groups = defaultdict(list)
    for name, points in series.items():
        groups[tuple(points)].append(name)
    height = 385 + 21*len(groups)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<g font-family="sans-serif" font-size="15" fill="#192d3d">',
             f'<text x="72" y="26" font-size="20">{escape(title)}</text>']
    for i in range(6):
        y = 340-56*i
        parts.append(f'<path d="M75 {y}h900" stroke="#dedede"/>')
        parts.append(f'<text x="66" y="{y+5}" text-anchor="end">{limit*i/5:.0f}</text>')
    for n in (1, *CHECKPOINTS):
        x = 75 + (n-1)*900/511
        parts.append(f'<text x="{x:.2f}" y="363" text-anchor="middle">{n}</text>')
    palette = ("#00629a", "#ba4800", "#00845e", "#6f3eba", "#96365e", "#245738", "#685413", "#305177")
    for i, (points, names) in enumerate(groups.items()):
        color = palette[i]
        coords = " ".join(f"{75+x*900/511:.2f},{340-v*280/limit:.2f}"
                          for x, v in enumerate(points) if v is not None)
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.5"/>')
        parts.append(f'<text x="75" y="{385+21*i}" fill="{color}">{escape(" = ".join(names))}</text>')
    parts.append("</g></svg>")
    path.write_text("\n".join(parts)+"\n", encoding="utf-8", newline="\n")


def _curves(out, paths):
    totals = {b: [defaultdict(int) for _ in range(512)] for b in BRANCHES}
    projects = []
    for project, rows in paths.items():
        for b in BRANCHES:
            running = defaultdict(int)
            for i, step in enumerate(rows[b]):
                for k, v in step.items():
                    running[k] += v
                    totals[b][i][k] += running[k]
                projects.append(dict(project=project, branch=b, step=i+1, **running))
    _csv(out / "project-curves.csv", projects)
    table, costs, quality = [], {}, {}
    for b in BRANCHES:
        costs[b] = []
        solved, errors = [], []
        for i, total in enumerate(totals[b], 1):
            success = _ratio(total["solved"], total["eligible"])
            error = total["errors"]/total["assignments"]
            table.append(dict(branch=b, step=i, **total, success=success, accepted_error=error))
            costs[b].append(total["cost"])
            solved.append(100*success if success is not None else None)
            errors.append(100*error)
        quality[b+" решения"] = solved
        quality[b+" ошибки"] = errors
    _csv(out / "curves.csv", table)
    _chart(out / "cost.svg", "Сумма замеров с начала серии · шаг", costs,
           max(line[-1] for line in costs.values()))
    _chart(out / "quality.svg", "Решения / разрешённые и принятые ошибки / все, % · шаг",
           quality, 100)


def aggregate(project_dirs: list[Path], out: Path) -> dict:
    """От полученных каталогов проектов; результат координатора не требуется."""
    if not project_dirs:
        raise ValueError("III: at least one project required")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    results, payback, profiles, transfer = [], [], [], []
    paths = {}
    for path in map(Path, project_dirs):
        rows, descriptor = read_rows(path)
        project = descriptor["project"]
        if project in paths:
            raise ValueError("III: duplicate project")
        result = summarize(rows, descriptor)
        results.append(result)
        for base, item in result["details"]["comparisons"].items():
            payback.append(_payback(project, base, item))
        paths[project] = {b: [] for b in BRANCHES}
        for r in rows:
            if r["series"] == "own":
                paths[project][r["branch"]].append(count([r]))
        profiles.extend(_profile_rows(project, path))
        transfer.extend(_transfer_log(rows))
    branches = {b: _sum(r["branches"][b] for r in results) for b in BRANCHES}
    pairs = {b: _pair(results, b) for b in BRANCHES if b != "FULL"}
    costs = _sum(r["details"]["costs"] for r in results)
    cohorts = {}
    for cadence in ("dense", "sparse", "all"):
        group = [r for r in results if cadence == "all" or r["details"]["trajectory"]["cadence"] == cadence]
        if group:
            cohorts[cadence] = {str(s): {b: _sum(r["details"]["checkpoints"][str(s)][b]
                                                 for r in group) for b in BRANCHES}
                                for s in CHECKPOINTS}
    snapshots, starts = [], []
    for s in CHECKPOINTS:
        shots = [r["details"]["snapshots"][str(s)] for r in results]
        price = sum(p["prefix"]["cost"] for p in shots)
        for b in SNAPSHOTS:
            direct = _sum(p["fresh"][b] for p in shots)
            snapshots.append(dict(step=s, branch=b, prefix=price,
                                  with_prefix=price+direct["cost"], **direct))
    training = sum(r["details"]["training"]["cost"] for r in results)
    for block in BLOCKS:
        for horizon in HORIZONS:
            for b in STARTS:
                direct = _sum(r["details"]["starts"][block][str(horizon)][b] for r in results)
                source = 0 if b == "COLD" else training
                starts.append(dict(block=block, step=horizon, branch=b, source=source,
                                   with_source=source+direct["cost"], **direct))
    _curves(out, paths)
    for stem, table in (("payback", payback), ("profiles", profiles), ("snapshots", snapshots),
                        ("transfer", transfer), ("starts", starts)):
        _csv(out / (stem+".csv"), table)
    checks = [dict(cadence=name, step=n, branch=b, saving_vs_guard=_saving(t["cost"], c["GUARD"]["cost"]), **t)
              for name, series in cohorts.items() for n, c in series.items() for b, t in c.items()]
    _csv(out / "checkpoints.csv", checks)
    summary = dict(projects=len(results), branches=branches, comparisons=pairs, costs=costs,
                   checkpoints=cohorts, snapshots=snapshots, starts=starts)
    (out / "aggregate.json").write_bytes(canonical(summary) + b"\n")
    return summary
