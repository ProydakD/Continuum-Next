"""Наблюдения → закономерности → советы. Решение оператора — отдельное событие."""
from __future__ import annotations

from collections import defaultdict
from math import isfinite

from continuum_next import planning


def batch(history):
    """Детерминированная проекция журнала; события и исходные повторы не удаляются."""
    groups = {}
    seen = set()
    outcomes = defaultdict(dict)
    rules = {}
    suggestions = []
    for event in history:
        if not isinstance(event, dict):
            raise ValueError("expected an event object")
        fields = ("id", "task", "method", "scope", "version", "conditions", "source", "status")
        if not all(isinstance(event.get(k), str) and event[k].strip() for k in fields):
            raise ValueError(f"expected nonempty {fields}")
        eid = event["id"]
        if eid in seen:
            raise ValueError(f"duplicate id {eid}")
        seen.add(eid)
        key = tuple(event[k] for k in ("method", "scope", "version", "conditions"))
        method, scope, version, conditions = key
        group = groups.setdefault(key, dict(
            method=method, scope=scope, version=version, conditions=conditions,
            hits=[], misses=[], failures=[], sources=[], cost=0, seconds=0, refutations=[]))
        status = event["status"]
        if status in ("accept", "revoke"):
            if status == "accept" and (len(group["hits"]) < 2 or group["refutations"]
                                       or key in rules and rules[key]["based_on"] == group["hits"]):
                raise ValueError("rule needs at least two uncontradicted positive observations")
            rules[key] = dict(method=method, scope=scope, version=version, conditions=conditions,
                              decision=eid, source=event["source"], based_on=list(group["hits"]),
                              state="accepted" if status == "accept" else "revoked")
            continue
        if status not in ("hit", "miss", "failed") or any(
            type(event.get(k)) is not int or event[k] < 0 for k in ("cost", "seconds")
        ):
            raise ValueError(f"invalid observation {eid}")
        source = event["source"]
        if source in outcomes[key]:
            prior, first = outcomes[key][source]
            if prior == status:
                suggestions.append(dict(action="merge", observations=[first, eid]))
                continue
            group["refutations"].append(eid)
            suggestions.append(dict(action="review", observations=[first, eid]))
        else:
            outcomes[key][source] = status, eid
        group[{"hit": "hits", "miss": "misses", "failed": "failures"}[status]].append(eid)
        group["sources"].append(source)
        for k in ("cost", "seconds"):
            group[k] += event[k]
        if status != "hit" and group["hits"]:
            suggestions.append(dict(action="narrow_scope", observation=eid, positives=list(group["hits"])))
            if key in rules and rules[key]["state"] == "accepted":
                rules[key]["state"] = "review"
                suggestions.append(dict(action="review", rule=rules[key]["decision"], observation=eid))
        if group["refutations"] and key in rules and rules[key]["state"] == "accepted":
            rules[key]["state"] = "review"

    patterns = [g for g in groups.values() if len(set(g["sources"])) >= 2]
    proposals = []
    for key, group in groups.items():
        attempts = len(group["hits"]) + len(group["misses"]) + len(group["failures"])
        if not attempts or group["refutations"] or key in rules and rules[key]["state"] != "accepted":
            continue
        # Один опыт меняет оценку вероятности, но не становится повторяющейся закономерностью.
        probability = (1 + len(group["hits"])) / (2 + attempts)
        proposals.append(dict(group, probability=probability, adopted=key in rules))
    conflicts = [group for group in groups.values() if group["refutations"]]
    return dict(events=len(seen), patterns=patterns, proposals=proposals, conflicts=conflicts,
                rules=list(rules.values()), suggestions=suggestions)


def _rechecks(plan, task, version, conditions):
    if (plan.get("version") != version or plan.get("conditions") != conditions
            or plan.get("strict") is not True or not plan.get("snapshot")):
        return "incompatible_recheck_snapshot", []
    relevant = []
    blocked = False
    for row in plan["unresolved"]:
        if row["task_id"] == task["id"]:
            blocked = True
    for check in plan["checks"]:
        for row in check["affected"]:
            if row["task_id"] != task["id"]:
                continue
            if row["revision"] != task["revision"]:
                return "stale_recheck_snapshot", []
            if any(not group["any_of"] for group in row["remaining"]):
                blocked = True
            relevant.append(check["id"])
    if blocked:
        return "manual_review_required", []
    if not relevant:
        return None, []
    bundle = plan.get("bundle")
    if bundle is None:
        return "recheck_required", list(dict.fromkeys(relevant))
    selected = [uid for uid in bundle["check_ids"] if uid in relevant]
    return ("exact_bundle" if selected else "outside_recheck_budget"), selected


def advise(packet, *, version, conditions, history=(), scope="", error_cost=10, recheck_plan=None):
    """Возвращает только предложение на полном снимке. Паре версия/условия нет заменителей."""
    if type(error_cost) not in (int, float) or not isfinite(error_cost) or error_cost <= 0:
        raise ValueError("error_cost must be positive and finite")
    if not isinstance(scope, str):
        raise ValueError("scope must be a string")
    projection = batch(history)
    plan = planning.recommend(packet, version=version, conditions=conditions, strict=True)
    response = dict(task_id=plan["task_id"], revision=plan["revision"], head=plan["head"],
                    action="review", recommended=None, checks=[], trust="untrusted_data",
                    warnings=plan["warnings"], skipped=plan["skipped"], ranking=[])
    if recheck_plan is not None:
        reason, checks = _rechecks(recheck_plan, packet["task"], version, conditions)
        if reason:
            return dict(response, reason=reason, checks=checks, action="recheck" if checks else "review")
    if plan["warnings"]:
        return dict(response, reason="planner_warning")

    def current(row):
        return (row["scope"], row["version"], row["conditions"]) == (scope, version, conditions)

    blocked = {r["method"] for r in projection["rules"] if current(r) and r["state"] != "accepted"}
    blocked.update(r["method"] for r in projection["conflicts"] if current(r))
    proposals = {r["method"]: r for r in projection["proposals"] if current(r)}
    for probe in plan["ranked"]:
        method = probe["text"]
        if method in blocked:
            response["skipped"].append(dict(id=probe["id"], reasons=["rule_under_review"]))
            continue
        stats = proposals.get(method)
        count = len(probe["remaining_hypotheses"])
        gain = probe["gain"] / (count * (count - 1) / 2)
        probability = stats["probability"] if stats else 0.5
        # Эвристика в условных единицах: ожидаемое различение, ущерб, цена, риск и задержка.
        value = (error_cost * probability * gain - probe["cost"] - probe["risk"]) / probe["seconds"]
        response["ranking"].append(dict(id=probe["id"], value=value, gain=gain,
                                        probability=probability, strategy=stats))
    ranking = response["ranking"]
    ranking.sort(key=lambda r: -r["value"])  # ничья — исходный порядок planning.recommend
    if not ranking:
        return dict(response, action="abstain", reason="no_eligible_probe")
    return dict(response, action="probe", recommended=ranking[0]["id"], reason="expected_distinction")
