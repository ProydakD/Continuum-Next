"""Парные контрасты P3. Единица пересэмплирования — целый проект."""
from __future__ import annotations

import math
import random
from itertools import groupby
from operator import itemgetter


def project_draws(plan):
    """Один и тот же вектор индексов для обеих сторон и всех контрастов."""
    projects = range(len(plan["projects"]))
    if len(projects) < 2:
        return []
    rng = random.Random(plan["bootstrap_seed"])
    return [itemgetter(*rng.choices(projects, k=len(projects))) for _ in range(plan["bootstrap_draws"])]


def percentile(ordered, probability):
    position = probability * (len(ordered) - 1)
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def effect(numerators, denominators, draws, family):
    """Отношение сумм, а не среднее проектных процентов с разными знаменателями."""
    result = dict(estimate=None, ci95=None, ci_family95=None, draws=0, undefined_draws=0)
    if None in numerators or None in denominators:
        return dict(result, reason="unmeasured")
    total = sum(denominators)
    if not total:
        return dict(result, reason="zero_denominator")
    result["estimate"] = 100 * sum(numerators) / total
    if not draws:
        return dict(result, reason="incomplete_or_single_project")
    samples = []
    for select in draws:
        denominator = sum(select(denominators))
        if denominator:
            samples.append(100 * sum(select(numerators)) / denominator)
    result.update(draws=len(draws), undefined_draws=len(draws) - len(samples))
    if len(draws) != len(samples):
        return dict(result, reason="undefined_bootstrap_denominator")
    samples.sort()
    for name, alpha in (("ci95", .05), ("ci_family95", .05 / family)):
        result[name] = [percentile(samples, alpha / 2), percentile(samples, 1 - alpha / 2)]
    return result


def _outcomes(pairs, field):
    wins = losses = 0
    for candidate, control in pairs:
        wins += candidate[field] > control[field]
        losses += candidate[field] < control[field]
    return dict(pairs=len(pairs), wins=wins, losses=losses, ties=len(pairs) - wins - losses,
                difference_pp=100 * (wins - losses) / len(pairs) if pairs else None)


def _payback(pairs, field, prepare):
    """Проверяем каждый префикс, даже если его нет в таблице срезов."""
    first = sustained = None
    solved = correct = stale = 0
    candidate = control = prepare
    for step, block in groupby(pairs, lambda pair: pair[0]["step"]):
        for a, b in block:
            if a[field] is None or b[field] is None or not a["judged"] or not b["judged"]:
                return dict(first=None, sustained=None, reason="unmeasured_or_incomplete")
            candidate += a[field]
            control += b[field]
            solved += a["solved"] - b["solved"]
            correct += a["correct"] - b["correct"]
            stale += a["stale_used"] - b["stale_used"]
        if candidate < control and solved >= 0 and correct >= 0 and stale <= 0:
            first = first or step
            sustained = sustained or step
        else:
            sustained = None
    return dict(first=first, sustained=sustained, candidate=candidate, control=control, saved=control - candidate)


def _projects(rows, names):
    blocks = {name: [] for name in names}
    for row in rows:
        blocks[row["project"]].append(row)
    totals = {}
    for field in ("solvable", "solved", "elapsed_ns", "tokens", "repeats"):
        totals[field] = []
        for block in blocks.values():
            values = [r[field] for r in block]
            totals[field].append(None if None in values else sum(values))
    return totals


def _saving(candidate, control, prepare, draws, family):
    # Разовая общая подготовка распределена поровну между проектами.
    # Масштабируем обе суммы на N, сохраняя целые наносекунды.
    n = len(candidate)
    difference = [None if None in (a, b) else n * (b - a) for a, b in zip(candidate, control, strict=True)]
    denominator = [None if b is None else n * b + prepare for b in control]
    return effect(difference, denominator, draws, family)


def contrasts(arms, plan, prepare, draws, family, terminal):
    """Строки выровнены по (шаг, проект, повтор) после сверки полного плана."""
    result = {}
    if terminal:
        projects = {name: _projects(rows, plan["projects"]) for name, rows in arms.items()}
    for name in plan["comparisons"]:
        if name == "interaction":
            continue
        left, right = name.split("/")
        pairs = list(zip(arms[left], arms[right], strict=True))
        solvable = [(a, b) for a, b in pairs if a["solvable"]]
        comparison = dict(solved=_outcomes(solvable, "solved"), correct=_outcomes(pairs, "correct"),
                          missing_pairs=sum(not (a["judged"] and b["judged"]) for a, b in pairs))
        result[name] = comparison
        if not terminal:
            continue
        a, b = projects[left], projects[right]
        delta = [x - y for x, y in zip(a["solved"], b["solved"], strict=True)]
        comparison["solved_pp"] = effect(delta, a["solvable"], draws, family)
        comparison["saving_pct"] = {
            key: _saving(a[key], b[key], prepare if key == "elapsed_ns" else 0, draws, family)
            for key in ("elapsed_ns", "tokens", "repeats")
        }
        comparison["payback"] = dict(elapsed_ns=_payback(pairs, "elapsed_ns", prepare),
                                     tokens=_payback(pairs, "tokens", 0))
        for kind, positive in (("wins", True), ("losses", False)):
            comparison[kind] = [dict(project=x["project"], step=x["step"], candidate=x["id"], control=y["id"])
                                for x, y in solvable if x["judged"] and y["judged"]
                                and x["solved"] != y["solved"] and x["solved"] == positive][:3]
    n1 = result["N1/N0"]["solved"]["difference_pp"]
    s1 = result["S1/S0"]["solved"]["difference_pp"]
    result["interaction"] = dict(estimate=None if n1 is None else n1 - s1)
    if terminal:
        delta = [n1 - n0 - s1 + s0 for n1, n0, s1, s0 in zip(
            *(projects[arm]["solved"] for arm in ("N1", "N0", "S1", "S0")), strict=True)]
        result["interaction"] = effect(delta, projects["S0"]["solvable"], draws, family)
    return result
