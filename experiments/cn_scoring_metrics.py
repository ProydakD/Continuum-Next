"""Парные показатели R5. Единица пересэмплирования — целый проект, а не наблюдение."""
from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from operator import itemgetter
from statistics import median

STAGES = ("first", "filtered", "final")
DRAWS = 10_000
SEED = 20261224
CONTROLS = ("B2", "B6", "START")


def _divide(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def _total(values):
    return None if None in values else sum(values)


def _costs(rows, solved):
    fields = ("tokens_in", "tokens_out", "tokens", "usd", "elapsed_ms", "wait_ms", "work_ms",
              "human_minutes", "manual_edits", "storage_bytes", "update_ms")
    costs = {}
    for key in fields:
        values = [row.get(key) for row in rows]
        missing = values.count(None)
        known = [value for value in values if value is not None]
        subtotal = sum(known) if known else None
        item = {"unknown": missing, "mean": None if missing else subtotal / len(rows)}
        if key == "storage_bytes":
            # Объём на диске — снимок, не накопительная стоимость.
            item["peak"] = None if missing else max(known)
        else:
            item["observed_sum"] = subtotal
            item["total"] = None if missing else subtotal
            item["per_solved"] = _divide(item["total"], solved)
        if key.endswith("_ms"):
            item["median"] = None if missing else median(known)
            item["p95"] = None if missing else sorted(known)[math.ceil(len(rows) * .95) - 1]
        if key == "manual_edits":
            item["fraction_assignments_edited"] = None if missing else sum(x > 0 for x in known) / len(rows)
        costs[key] = item
    return costs


def _measure(row, answer):
    result = {k: row[k] for k in ("project", "step", "repeat", "status", "reason", *STAGES, "tokens_in",
                                 "tokens_out", "usd", "elapsed_ms", "wait_ms", "repeats_unjustified")}
    for key in ("human_minutes", "manual_edits", "storage_bytes", "update_ms"):
        result[key] = row.get(key)
    elapsed, wait = row["elapsed_ms"], row["wait_ms"]
    result["work_ms"] = elapsed - wait if None not in (elapsed, wait) else None
    result["tokens"] = _total((row["tokens_in"], row["tokens_out"]))
    result["solvable"] = not answer["refusal"]
    result["at_risk"] = bool(answer["stale"])
    for stage in STAGES:
        result[f"correct_{stage}"] = row[stage] in answer["correct"] and (stage != "final" or row["status"] == "ok")
        result[f"stale_{stage}"] = row[stage] in answer["stale"]
    if "edges" in answer:
        expected, seen = set(answer["edges"]), set(row["edges"])
        result["tp"] = len(expected & seen)
        result["fp"] = sorted(seen - expected)
        result["fn"] = sorted(expected - seen)
    return result


def _edge_scores(total):
    tp, fp, fn = (total[key] for key in ("tp", "fp", "fn"))
    return {"tp": tp, "fp": fp, "fn": fn, "precision": _divide(tp, tp + fp),
            "recall": _divide(tp, tp + fn), "f1": _divide(2 * tp, 2 * tp + fp + fn)}


def _edges(rows):
    by_project = defaultdict(Counter)
    errors = []
    for row in rows:
        by_project[row["project"]].update(tp=row["tp"], fp=len(row["fp"]), fn=len(row["fn"]))
        if row["fp"] or row["fn"]:
            errors.append({k: row[k] for k in ("project", "step", "repeat", "fp", "fn")})
    project_scores = [_edge_scores(c) for c in by_project.values()]
    macro = {"projects": len(project_scores)}
    for metric in ("precision", "recall", "f1"):
        scores = [p[metric] for p in project_scores]
        macro[metric] = _divide(_total(scores), len(scores))
        defined = [x for x in scores if x is not None]
        macro[f"{metric}_mean_defined"] = _divide(sum(defined), len(defined))
        macro[f"{metric}_undefined"] = scores.count(None)
    return {"micro": _edge_scores(sum(by_project.values(), Counter())), "macro": macro, "errors": errors}


def _counts(rows):
    return {
        "assigned": len(rows),
        "solvable": sum(r["solvable"] for r in rows),
        "solved": sum(r["solvable"] and r["correct_final"] for r in rows),
        "at_risk": sum(r["at_risk"] for r in rows),
        "stale_final": sum(r["stale_final"] for r in rows),
        "repeats": sum(r["repeats_unjustified"] for r in rows),
        "tokens": _total([r["tokens"] for r in rows]),
        "elapsed": _total([r["elapsed_ms"] for r in rows]),
    }


def _outcomes(rows):
    result = _counts(rows)
    n = len(rows)
    correct = sum(row["correct_final"] for row in rows)
    result.update(status=dict(Counter(r["status"] for r in rows)),
                  quality=_divide(result["solved"], result["solvable"]),
                  correct_actions=correct, accuracy=correct / n,
                  required_refusals=n - result["solvable"], correct_refusals=correct - result["solved"],
                  repeats_per_assignment=result["repeats"] / n)
    result["stages"] = {}
    for stage in STAGES:
        stale = sum(row[f"stale_{stage}"] for row in rows)
        result["stages"][stage] = {
            "correct": sum(row[f"correct_{stage}"] for row in rows),
            "missing": sum(row[stage] is None for row in rows),
            "stale": stale, "stale_rate": _divide(stale, result["at_risk"]),
        }
    return result


def _percentile(samples, p):
    index = (len(samples) - 1) * p
    low, high = math.floor(index), math.ceil(index)
    return samples[low] + (index - low) * (samples[high] - samples[low])


def _interval(numerators, denominators, *, adjusted):
    interval = {"ci95": None, "ci_family95": None, "draws": 0}
    count = len(numerators)
    if count < 2 or None in numerators or not sum(denominators):
        return interval
    # Генератор сбрасывается во всех сравнениях: один и тот же вектор проектов на итерацию.
    rng = random.Random(SEED)
    population = range(count)
    samples = []
    for _ in range(DRAWS):
        select = itemgetter(*rng.choices(population, k=count))
        total = sum(select(denominators))
        if total:
            samples.append(sum(select(numerators)) / total)
    interval.update(draws=DRAWS, undefined_draws=DRAWS - len(samples))
    if len(samples) != DRAWS:  # Не удаляем проекты без знаменателя ради более узкого интервала.
        return interval
    samples.sort()
    for name, alpha in (("ci95", .05), ("ci_family95", .05 / 15)):
        if name == "ci95" or adjusted:
            interval[name] = [_percentile(samples, alpha / 2), _percentile(samples, 1 - alpha / 2)]
    return interval


def _compare(candidate, control, thresholds, *, adjusted):
    comparisons = {}
    for metric, denominator in (("solved", "solvable"), ("stale_final", "at_risk"),
                                ("repeats", "assigned"), ("tokens", "assigned"), ("elapsed", "assigned")):
        quality = metric == "solved"
        endpoint = "quality_difference" if quality else f"{metric}_reduction"
        left = [p[metric] for p in candidate]
        right = [p[metric] for p in control]
        total = sum(p[denominator] for p in candidate)
        rate, base = _divide(_total(left), total), _divide(_total(right), total)
        diff = None if rate is None or base is None else rate - base
        effect = diff if quality else _divide(None if diff is None else -diff, base)
        result = {"candidate": rate, "control": base, "difference": diff, "effect": effect,
                  "target": thresholds[endpoint], "ci95": None, "ci_family95": None, "draws": 0}
        if effect is not None:
            # При равных знаменателях в каждой паре сокращаем их до пересэмплирования.
            numerators = [(a - b if quality else b - a) for a, b in zip(left, right)]
            denominators = [p[denominator] for p in candidate] if quality else right
            result.update(_interval(numerators, denominators, adjusted=adjusted))
        comparisons[endpoint] = result
    return comparisons


def _pair_side(row):
    return {key: row[key] for key in ("status", "reason", *STAGES, "correct_final", "stale_final", "tokens",
                                      "repeats_unjustified", "elapsed_ms")}


def summarize(manifest, trials, truth, plan):
    projects = manifest["projects"]
    groups = manifest.get("project_clusters", {})
    clusters = len(set(groups.values())) if groups else len(projects)
    arms = manifest["arms"]
    candidate = manifest.get("candidate", "B7" if "B7" in arms else None)
    pairs = []
    costs = {"arms": {}}
    metrics = {"assigned": len(trials), "projects": len(projects), "steps": manifest["steps"],
               "repeats": manifest["repeats"], "unavailable": manifest["unavailable"], "candidate": candidate,
               "arms": {}, "comparisons": {}, "slices": {},
               "bootstrap": {"unit": "project_cluster" if groups else "project", "clusters": clusters,
                             "seed": SEED, "draws": DRAWS, "family": 15},
               "interpretation": "descriptive_only"}
    rows = {arm: [] for arm in arms}
    counts = {}
    for project in projects:
        for step in range(1, manifest["steps"] + 1):
            answer = truth[project, step]
            for repeat in range(1, manifest["repeats"] + 1):
                for arm in arms:
                    trial = trials[project, step, repeat, arm]
                    rows[arm].append(_measure(trial, answer))
                if candidate:
                    left = _pair_side(rows[candidate][-1])
                    for arm in arms:
                        if arm != candidate:
                            pairs.append({"project": project, "step": step, "repeat": repeat, "candidate": candidate,
                                          "control": arm, "left": left, "right": _pair_side(rows[arm][-1])})
    for arm, observed in rows.items():
        blocks = defaultdict(list)
        for row in observed:
            project = row["project"]
            blocks[groups.get(project, project)].append(row)
        counts[arm] = [_counts(block) for block in blocks.values()]
        result = _outcomes(observed)
        costs["arms"][arm] = _costs(observed, result["solved"])
        if "tp" in observed[0]:
            result["edges"] = _edges(observed)
        metrics["arms"][arm] = result
    for start, end in plan["design"]["slices"]:
        if end <= manifest["steps"]:
            metrics["slices"][f"{start}-{end}"] = {
                arm: _outcomes([r for r in observed if start <= r["step"] <= end])
                for arm, observed in rows.items()
            }
    if candidate:
        for arm in sorted(arms, key=lambda a: CONTROLS.index(a) if a in CONTROLS else len(CONTROLS)):
            if arm != candidate:
                metrics["comparisons"][arm] = _compare(counts[candidate], counts[arm],
                                                       plan["scoring"]["ordered_endpoints"],
                                                       adjusted=candidate == "B7" and arm in CONTROLS)
    costs["total"] = {key: _total([c[key]["total"] for c in costs["arms"].values()])
                      for key in ("tokens_in", "tokens_out", "tokens", "usd", "human_minutes", "manual_edits")}
    return {"metrics": metrics, "costs": costs, "pairs": pairs}
