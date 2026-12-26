"""Контракт kit/evidence: ни одна отсутствующая пара не исключается из знаменателя."""
import json
import math
from statistics import fmean

from .intervals import ARMS, GOALS, SEEDS, bootstrap, estimate, judge, lower, panel_names, rate_interval, stability


def parse(text):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("повтор ключа JSON")
        return obj

    return json.loads(text, object_pairs_hook=unique)


def validate(roster, rows):
    if not isinstance(roster, dict) or not roster or not set(roster) <= GOALS.keys():
        raise ValueError("неверный список серий")
    expected = set()
    for study, ids in roster.items():
        if not isinstance(ids, list) or not ids or not all(
            isinstance(i, str) and i and i == i.strip() for i in ids
        ) or len(set(ids)) != len(ids):
            raise ValueError("неверные или повторные ID проектов")
        expected.update((m, p) for m in panel_names(study) for p in ids)

    seen = {}
    violations = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {
            "metric", "project", "candidate", "reference", "a", "b", "violations"
        }:
            raise ValueError("неверные поля строки")
        m, p = row["metric"], row["project"]
        if not isinstance(m, str) or not isinstance(p, str) or (m, p) not in expected or (m, p) in seen:
            raise ValueError(f"неожиданная или повторная пара: {m}, {p}")
        study = m.removesuffix("_guard")
        if (row["candidate"], row["reference"]) != ARMS.get(m, ARMS[study]):
            raise ValueError(f"неверные ветви: {m}")
        count = row["violations"]
        if type(count) is not int or count < 0:
            raise ValueError("неверное число нарушений")
        if count:
            violations.append([m, p, count])
        pair = row["a"], row["b"]
        for value in pair:
            if (type(value) not in (float, int) or not math.isfinite(value)
                    or not (value > 0 if study in ("II", "III") else 0 <= value <= 1)):
                raise ValueError(f"недопустимое значение: {m}, {p}")
        seen[m, p] = pair
    return seen, sorted(expected - seen.keys()), sorted(violations)


def missing_bounds(study, pairs, n, guard):
    if study in ("II", "III"):
        return None  # Нет известного диапазона положительных затрат.
    known = [a - b for a, b in pairs]
    bounds = {}
    for name, value in (("worst", -1), ("best", 1)):
        filled = known + [value] * (n - len(known))
        bounds[name] = dict(effect=fmean(filled), interval=rate_interval(filled, guard))
    return bounds


def screen_families(roster, families):
    """Поиск совпадений, но не доказательство независимости или отсутствия общего автора."""
    collision_fields = ("project", "group", "content_sha256", "structure_sha256")
    report = {}
    for study, ids in roster.items():
        records = [r for r in families if r["series"] == study]
        if not records:
            report[study] = dict(status="not_indexed")
            continue
        expected = set(ids)
        check = {r["project"] for r in records if r["split"] == "check"}
        hits = {}
        for field in collision_fields:
            index = {}
            for record in records:
                token = record.get(field)
                if not isinstance(token, str) or not token.strip():
                    raise ValueError(f"{study}: нет {field} для проверки родства")
                index.setdefault(token, []).append([record["split"], record["project"]])
            overlaps = [sorted(group) for group in index.values()
                        if len(group) > 1 and any(p in expected for _, p in group)]
            if overlaps:
                hits[field] = sorted(overlaps)
        report[study] = dict(status="review_required" if hits or check != expected else "no_match_found",
                             absent_in_roster=sorted(check - expected), not_check=sorted(expected - check),
                             collisions=hits)
    return report


def describe_panel(study, pairs, guard, replicates):
    goal = GOALS[study][guard]
    n = len(pairs)
    point = estimate(study, pairs)
    a, b = zip(*pairs)
    diagnostics = dict(tied_projects=sum(x == y for x, y in pairs),
                       candidate_mean=fmean(a), reference_mean=fmean(b))
    loo = None
    if n > 1:
        leave_out = [estimate(study, pairs[:i] + pairs[i + 1:]) for i in range(n)]
        loo = [min(leave_out), max(leave_out)]
    diagnostics["leave_one_out"] = loo
    if study in ("II", "III"):
        intervals = [seed_result[guard] for seed_result in replicates]
        diagnostics.update(stability(study, goal, intervals, loo))
        interval = None if "degenerate" in diagnostics["reasons"] else intervals[0]
        # Реальное число независимых профилей и покрытие требуют внешней проверки.
        if n < 20:
            diagnostics["reasons"].append("small_bootstrap_pilot")
    else:
        deltas = [x - y for x, y in pairs]
        interval = rate_interval(deltas, guard)
        max_gain = [1 - y for y in b]
        diagnostics.update(best_if_all_win=lower([1.] * n, guard),
                           bound_if_candidate_perfect=lower(max_gain, guard),
                           possible_gain_if_candidate_perfect=fmean(max_gain), reasons=[])
    verdict = "inconclusive" if diagnostics["reasons"] else judge(interval, goal)
    return dict(projects=n, effect=point, minimum=goal, interval=interval, diagnostics=diagnostics,
                point_reaches_goal=point >= goal, comparison=verdict)


def analyze(roster, seen, missing, violations):
    scores, studies = {}, {}
    for study in sorted(GOALS):
        if study not in roster:
            status = "owner_hold" if study in ("IV", "VI") else "not_submitted"
            studies[study] = dict(status=status, reasons=[status])
            continue
        ids = sorted(roster[study])
        names = panel_names(study)
        panels = [[seen[m, p] for p in ids if (m, p) in seen] for m in names]
        reasons = ["family_independence_and_child_assignments_require_audit"]
        status = "pilot_only"
        if any(len(pairs) != len(ids) for pairs in panels):
            reasons.append("incomplete")
            status = "blocked"
            for i, m in enumerate(names):
                scores[m] = dict(projects=len(ids), recorded=len(panels[i]), minimum=GOALS[study][i],
                                 effect=None, interval=None, comparison="blocked",
                                 completion_bounds=missing_bounds(study, panels[i], len(ids), i))
        else:
            replicates = []
            if study in ("II", "III"):
                replicates = [bootstrap(study, panels, seed) for seed in SEEDS]
            for i, m in enumerate(names):
                scores[m] = describe_panel(study, panels[i], i, replicates)
                reasons.extend(m + ":" + r for r in scores[m]["diagnostics"]["reasons"])
        if any(m in names for m, _, _ in violations):
            status = "veto"
            reasons.append("guarantee_violation")
        studies[study] = dict(status=status, reasons=reasons, projects=len(ids),
                              both_lower_pass=all(scores[m]["comparison"] == "passes_lower" for m in names))
    return dict(metrics=scores, studies=studies, missing=missing, violations=violations,
                rows=len(seen), grants_acceptance=False)
