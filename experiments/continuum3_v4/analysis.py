"""Парный анализ. Проекты не раскладываются на шаги, зеркала или варианты."""
from collections import Counter, defaultdict
import csv
from math import comb
from statistics import median

import numpy as np

from . import adaptation, pilot, suite, trajectory_analysis, transfer_report
from .design import BOOTSTRAP, ENDPOINTS
from .evidence import audit_chain, digest, file_hash, read, require, save

SUPPORTED = "поддержано в проверенных условиях"
REJECTED = "опровергнуто в проверенных условиях"
OPEN = "данных недостаточно"


def exact(win, loss):
    n = win + loss
    return min(1., 2 * sum(comb(n, k) for k in range(min(win, loss) + 1)) / 2**n)


def _values(project, branch, measure):
    row = project["branches"][branch]
    if measure == "binary":
        return int(row["solved"]), 1, int(row["solved"]), 1
    if measure == "quality":
        return (row["solved"], row["eligible"]) * 2
    if measure == "saving":
        return row["cost"], 1, row["cost"], 1
    rates = project["details"][branch]
    cells = [x for c, x in rates["cells"].items() if (c == "000") == (measure == "stable")]
    return rates[measure], 1, sum(x["solved"] for x in cells), sum(x["eligible"] for x in cells)


def _difference(a, b, measure):
    return 1 - a / b if measure == "saving" else a - b


def _interval(samples, alpha):
    return np.quantile(samples, (alpha/2, 1-alpha/2), method="linear").tolist()


def paired(results, arm, base, measure, block=1):
    """Пересэмплируем суммы числителей и знаменателей вместе, а не среднее экономий."""
    n = len(results)
    require(n and n % block == 0, "partial randomization block")
    left = np.asarray([_values(p, arm, measure) for p in results], dtype=float)
    right = np.asarray([_values(p, base, measure) for p in results], dtype=float)
    delta = _difference(left[:, 0]/left[:, 1], right[:, 0]/right[:, 1], measure)
    wins, losses = int(sum(delta > 0)), int(sum(delta < 0))
    def total(v):
        return dict(numerator=int(v[:, 2].sum()), denominator=int(v[:, 3].sum()),
                    value=float(v[:, 0].sum()/v[:, 1].sum()))
    a, b = total(left), total(right)
    m = n // block
    grouped = np.column_stack((left[:, :2], right[:, :2])).reshape(m, block, 4).sum(axis=1)
    rng = np.random.default_rng(BOOTSTRAP["seed"])
    idx = rng.integers(0, m, size=(BOOTSTRAP["draws"], m))
    u, v, x, y = grouped[idx].sum(axis=1).T
    simulated = _difference(u/v, x/y, measure)
    alpha = BOOTSTRAP["alpha"]
    adj = alpha / BOOTSTRAP["gates"]
    raw = _interval(simulated, alpha)
    simultaneous = _interval(simulated, adj)
    result = dict(arm=arm, baseline=base, measure=measure, n=n, units=m, block=block,
                  candidate=a, control=b, effect=_difference(a["value"], b["value"], measure),
                  wins=wins, losses=losses, ties=n-wins-losses, bootstrap95=raw,
                  ci95=raw, simultaneous=simultaneous)
    if measure == "binary":
        result.update(mcnemar=exact(wins, losses),
                      both=sum(bool(p["branches"][arm]["solved"] and p["branches"][base]["solved"])
                               for p in results))
        if not wins + losses:
            # При 0 расхождений bootstrap вырождается; |E(delta)| <= P(discordance).
            width = 1-(alpha/2)**(1/m)
            joint = 1-(adj/2)**(1/m)
            result.update(ci95=[-width, width], simultaneous=[-joint, joint], zero_discordance=True)
    return result


def _gate(result, minimum, strict):
    if result["effect"] is None:
        return OPEN
    lo, hi = result["simultaneous"]
    if hi < minimum or (strict and hi == minimum):
        return REJECTED
    if lo > minimum or (not strict and lo == minimum):
        return SUPPORTED
    return OPEN


def comparisons(series, score, phase):
    primary, secondary, verdicts = {}, {}, {}
    for key, (d, arm, base, measure, minimum, _) in ENDPOINTS.items():
        block = 8 if d == "IV" and phase == "final" else 1
        data = paired(series[d], arm, base, measure, block)
        if d == "II":
            data.update(missing_bounds=score["primary"]["bounds_missing"],
                        complete=score["primary"]["complete"], exploratory=True)
            if score["primary"]["difference"] is None:
                for k in ("candidate", "control", "effect", "ci95", "bootstrap95", "simultaneous",
                          "both", "wins", "losses", "ties", "mcnemar", "zero_discordance"):
                    data[k] = None
        elif d == "IV":
            secondary[key+"-by-project"] = paired(series[d], arm, base, measure)
        errors = {b: sum(p["branches"][b].get("errors", 0) for p in series[d]) for b in (arm, base)}
        decision = _gate(data, minimum, key == "V-empty")
        if (d == "III" and errors[arm] > errors[base]) or (d == "IV" and errors[arm]):
            decision = REJECTED
        if phase != "final" or (d == "II" and (not score["model_series_complete"] or any(
                row["technical_missing"] for row in score["rows"]))):
            decision = OPEN
        data.update(minimum=minimum, verdict=decision, accepted_errors=errors if d != "II" else None)
        primary[key] = data
    for d, group in (("I", ("I",)), ("II", ("II",)), ("III", ("III", "III-quality")),
                     ("IV", ("IV", "IV-stable")), ("V", ("V", "V-empty"))):
        flags = [primary[k]["verdict"] for k in group]
        verdicts[d] = REJECTED if REJECTED in flags else (OPEN if OPEN in flags else SUPPORTED)
    for d in ("I", "III", "V"):
        for base in ("INDEX", "RULES"):
            secondary[d+"-"+base] = paired(series[d], "FULL", base, "saving" if d == "III" else "binary")
    for base in ("KEEP", "RESET"):
        block = 8 if phase == "final" else 1
        secondary["IV-"+base] = paired(series["IV"], "ADAPT", base, "changed", block)
    return dict(phase=phase, bootstrap=BOOTSTRAP, primary=primary, descriptive=secondary, verdicts=verdicts)


def _csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _totals(results):
    return {branch: {k: sum(p["branches"][branch][k] for p in results) for k in counts}
            for branch, counts in results[0]["branches"].items()}


def _synthesis(results, dirs, families, out):
    cases, detailed = defaultdict(Counter), []
    for project, path, family in zip(results, dirs, families, strict=True):
        info = project["details"]
        for name, row in info["diagnostics"].items():
            cases[name]["projects"] += 1
            cases[name].update({k: int(v) for k, v in row.items() if isinstance(v, int)})
        first = audit_chain(path / "FULL.jsonl")[0]
        for branch, values in project["branches"].items():
            detailed.append(dict(project=first["project"], family=family, branch=branch, **values))
    _csv(out / "synthesis.csv", detailed)
    groups = {f: _totals([r for r, v in zip(results, families) if v == f]) for f in set(families)}
    save(out / "synthesis.json", dict(totals=_totals(results), diagnostics=cases, families=groups,
                                      recovery=sum(x["details"]["recovery_cost"] for x in results)))


def _resources(dirs):
    resources = {}
    for d, paths in dirs.items():
        rows = [read(f / "usage.json") for f in paths]
        summary = {k: sum(row[k] for row in rows) for k in ("wall_ns", "cpu_ns", "requests", "bytes")}
        summary.update(worker_peak_bytes=max((r["process_peak_bytes"] or 0 for r in rows)) or None,
                       n=len(rows), usd=None, tokens=None)
        if d in ("I", "V"):
            name = "profile.json" if d == "I" else "transfer-profile.json"
            profiles = [read(f / name) for f in paths]
            summary["branch_medians"] = {b: {
                k: median(p[b][k] for p in profiles) for k, value in stats.items()
                if isinstance(value, int)} for b, stats in profiles[0].items()}
        resources[d] = summary
    return resources


def report(root, vault, audit_dir, out):
    index, plan = suite.load(root, vault)
    check, score = read(audit_dir / "audit.json"), read(audit_dir / "pilot.json")
    require(check["assignments"] == digest(index) and check["score"] == digest(score)
            and check["receipt_head"] == pilot.status(root / "pilot")["head"], "stale recount")
    series, dirs, families, rows = defaultdict(list), defaultdict(list), [], []
    for item in index["projects"]:
        d = item["direction"]
        if d == "II":
            continue
        path = suite.location(root, item)
        require(suite.completed(root, item) and check["trials"][item["project"]] == file_hash(path / "done.json"),
                "unverified project")
        result = read(path / "result.json")
        series[d].append(result)
        dirs[d].append(path)
        if d == "I":
            families.append(item["family"])
        for branch, values in result["branches"].items():
            rows.append(dict(direction=d, project=item["project"], family=item["family"], index=item["index"],
                             input_hash=item["public"], branch=branch, **{k: values[k] for k in
                             ("solved", "eligible", "cost", "errors")}))
    series["II"] = score["projects"]
    require({d: len(v) for d, v in series.items()} == plan["sizes"], "missing project")
    table = comparisons(series, score, plan["phase"])
    table.update(prereg=index["prereg"], assignments=digest(index), pilot_head=check["receipt_head"])
    out.mkdir(parents=True, exist_ok=False)
    save(out / "effects.json", table)
    save(out / "resources.json", _resources(dirs))
    _csv(out / "projects.csv", rows)
    _csv(out / "effects.csv", [dict(endpoint=k, **{q: v[q] for q in (
        "arm", "baseline", "n", "units", "effect", "ci95", "simultaneous", "wins", "losses", "ties", "verdict")})
        for k, v in table["primary"].items()])
    _synthesis(series["I"], dirs["I"], families, out)
    trajectory_analysis.aggregate(dirs["III"], out / "III")
    adaptation.aggregate(dirs["IV"], out / "IV")
    transfer_report.aggregate(dirs["V"], out / "V")
    save(out / "pilot-summary.json", {k: v for k, v in score.items() if k not in ("rows", "costs", "judges")})
    return dict(table=file_hash(out / "effects.json"), verdicts=table["verdicts"])
