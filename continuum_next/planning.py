"""Выбор следующей проверки по явно объявленным исходам. Никаких запусков."""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
from itertools import combinations

from . import applicability
from .freshness import UNUSABLE
from .ledger import check_fields, identifier, references, require_complete_handoff, require_text

_COMMON = {"kind", "id", "text", "version", "conditions", "hypotheses", "seconds", "cost"}
_LIMIT = 1_000_000_000


def _integer(value: int, field: str, minimum: int = 0, maximum: int = _LIMIT) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be an integer in {minimum}..{maximum}")
    return value


def _common(item: dict, claims: dict, kind: str) -> dict:
    if item["kind"] != kind:
        raise ValueError(f"expected {kind}")
    hypotheses = references(item["hypotheses"], claims)
    if len(hypotheses) < (2 if kind == "experiment" else 1):
        raise ValueError(f"too few hypotheses for {kind}")
    return {
        "kind": kind, "id": identifier(item["id"]), "hypotheses": hypotheses,
        "text": require_text(item["text"], "text", 1500),
        "version": require_text(item["version"], "version", 128),
        "conditions": require_text(item["conditions"], "conditions", 500),
        "seconds": _integer(item["seconds"], "seconds", 1 if kind == "experiment" else 0),
        "cost": _integer(item["cost"], "cost"),
    }


def parse_experiment(item: dict, claims: dict) -> dict:
    """Привязать проект опыта к уже опубликованным активным гипотезам."""
    if not isinstance(item, dict):
        raise ValueError("expected an experiment object")
    check_fields(item, _COMMON | {"risk", "outcomes"})
    plan = _common(item, claims, "experiment")
    plan["risk"] = _integer(item["risk"], "risk", maximum=5)
    outcomes = item["outcomes"]
    if not isinstance(outcomes, list) or not 2 <= len(outcomes) <= 16:
        raise ValueError("expected 2..16 outcomes")
    tested = dict.fromkeys(plan["hypotheses"])
    always_excluded = set(tested)
    labels = set()
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            raise ValueError("expected an outcome object")
        check_fields(outcome, {"id", "excludes"})
        if identifier(outcome["id"]) in labels:
            raise ValueError("duplicate outcome id")
        labels.add(outcome["id"])
        always_excluded.intersection_update(references(outcome["excludes"], tested))
    if always_excluded:
        raise ValueError("a tested hypothesis must be possible in at least one outcome")
    return {**plan, "outcomes": outcomes}


def parse_attempt(item: dict, claims: dict, experiments: dict) -> dict:
    """У планового опыта вывод определяется объявленным исходом, а не текстом отчёта."""
    if not isinstance(item, dict):
        raise ValueError("expected an attempt object")
    check_fields(item, _COMMON | {"status", "result", "source", "retry_when"},
                 ("experiment", "outcome", "evidence_id"))
    attempt = _common(item, claims, "attempt")
    if "evidence_id" in item:
        attempt["evidence_id"] = identifier(item["evidence_id"])
    status = item["status"]
    if status not in ("observed", "refuted", "inconclusive", "failed"):
        raise ValueError("unknown attempt status")
    if "experiment" in item:
        plan = experiments.get(identifier(item["experiment"]))
        if plan is None:
            raise ValueError("unknown experiment")
        if (attempt["version"] != plan["version"] or attempt["conditions"] != plan["conditions"]
                or set(attempt["hypotheses"]) != set(plan["hypotheses"])):
            raise ValueError("version, conditions and hypotheses must match the experiment")
        if status == "refuted":
            raise ValueError("use observed and a declared outcome for a planned test")
        attempt["experiment"] = plan["id"]
        if status == "observed":
            if "outcome" not in item:
                raise ValueError("observed requires a declared outcome")
            label = identifier(item["outcome"])
            if not any(o["id"] == label for o in plan["outcomes"]):
                raise ValueError("outcome not declared in the experiment")
            attempt["outcome"] = label
    elif status == "observed":
        raise ValueError("observed requires a declared experiment")
    if "outcome" in item and status != "observed":
        raise ValueError("only an observed attempt may specify an outcome")
    return {**attempt, "status": status, "result": require_text(item["result"], "result", 1500),
            "source": require_text(item["source"], "source", 500),
            "retry_when": require_text(item["retry_when"], "retry_when", 500)}


def _differences(row: dict, version: str | None, conditions: str | None) -> list[str]:
    reasons = []
    if version is not None and row["version"] != version:
        reasons.append("version_changed")
    if conditions is not None and row["conditions"] != conditions:
        reasons.append("conditions_changed")
    return reasons


def _method(row: dict) -> tuple:
    return row["text"], frozenset(row["hypotheses"])


def attempt_history(packet: dict, plans: dict, version: str | None, conditions: str | None, *,
                    retry_failed: list[str] | None = None, strict: bool = False, signals=None) -> tuple[list, set, list]:
    """Единый разбор до ограничения размера справки. Не смешивать опыты в разных условиях."""
    evidence = {obs["id"]: obs for obs in packet.get("evidence", [])}
    claims = {c["id"]: c for c in packet["claims"]}
    strict = applicability.flag(strict) or packet.get("strict", False)
    measured = None

    @lru_cache(maxsize=2)
    def decisions_for(target_version):
        # Частое чередование двух версий не должно каждый раз обходить граф.
        return applicability.evaluate(packet, version=target_version, conditions=conditions,
                                      strict=True, signals=signals)

    attempts, warnings = [], []
    attempted = set()
    observed = {}
    pending = set()
    if retry_failed is not None:
        if not isinstance(retry_failed, list) or not 1 <= len(retry_failed) <= 16:
            raise ValueError("retry_failed requires 1..16 attempt IDs")
        pending = {identifier(key) for key in retry_failed}
        if len(pending) != len(retry_failed):
            raise ValueError("retry_failed requires distinct attempt IDs")
    for row in packet.get("attempts", []):
        if row.get("withdrawal"):
            continue
        reasons = _differences(row, version, conditions)
        if "experiment" in row and row["experiment"] not in plans:
            reasons.append("experiment_withdrawn")
        if key := row.get("evidence_id"):
            obs = evidence.get(key)
            if obs is None:
                raise ValueError("the handoff is missing referenced attempt evidence")
            claim = claims[obs["claim"]]
            observed_version = applicability.project_version(packet["task"], obs)
            # complete_basis может переносить вывод, но не версию проведённого опыта.
            issue = "version_different" if observed_version and observed_version != row["version"] else None
            if strict and not reasons and not issue:
                if measured is None:
                    if signals is None:
                        signals = applicability.handoff_signals(packet)
                    measured = applicability.measured_sources(signals)
                target, issue = applicability.observation_target(
                    packet["task"], claim, obs, measured, version=row["version"],
                    conditions=row["conditions"], strict=True)
                if not issue and claim["requires"]:
                    # Без фильтров версия и стенд всё равно заданы самой попыткой.
                    # Для полного основания оценка зависит от целевой версии.
                    decisions = decisions_for(row["version"])
                    if any(target not in decisions[p]["targets"] for p in claim["requires"]):
                        issue = "prerequisite"
            if issue or obs.get("binding_conflict"):
                row = dict(row, source_issue=issue or "binding_conflict")
        if (row.get("source_state") in UNUSABLE or row.get("source_state") == "withdrawn"
                or row.get("watch_issue") or row.get("source_issue")):
            if not reasons:
                warnings.append({"reason": "review_attempt_source", "attempt": row["id"], "source": row["source"]})
            reasons.append("needs_revalidation")
        report = {**row, "reasons": reasons, "excludes": []}
        attempts.append(report)
        if reasons:
            continue
        # Один подход может быть опубликован под разными ID. Для плановой
        # попытки берём описание метода из плана, а не из свободного отчёта.
        plan = plans[row["experiment"]] if "experiment" in row else row
        method = _method(plan)
        if row["id"] in pending and row["status"] == "failed":
            # Не вычитаем метод из множества: другая попытка по нему всё ещё может запрещать повтор.
            report["retry_requested"] = True
            pending.remove(row["id"])
        else:
            attempted.add(method)
        if row["status"] == "refuted":
            report["excludes"] = row["hypotheses"]
        elif row["status"] == "observed":
            effects = {o["id"]: o["excludes"] for o in plan.get("outcomes", [])}
            if row.get("outcome") not in effects:
                raise ValueError("the handoff is missing a declared outcome")
            report["excludes"] = effects[row["outcome"]]
            observed.setdefault((method, row["version"], row["conditions"]), []).append(report)

    if pending:
        raise ValueError("retry_failed requires current failed attempts for this version and conditions")
    # Не объединяем несовместимые выводы одного и того же опыта.
    for reports in observed.values():
        if len({frozenset(r["excludes"]) for r in reports}) > 1:
            warnings.append({"reason": "conflicting_observations", "experiment": reports[0]["experiment"],
                             "attempts": [r["id"] for r in reports]})
            for report in reports:
                report["reasons"].append("conflicting_observations")
                report["excludes"] = []
    return attempts, attempted, warnings


def _rank(plan: dict, remaining: set[str]) -> dict | None:
    tested = [h for h in plan["hypotheses"] if h in remaining]
    if len(tested) < 2:
        return None
    outcomes = [{"id": o["id"], "excludes": [h for h in o["excludes"] if h in remaining]}
                for o in plan["outcomes"]]
    # Равнозначные разбиения учитываем один раз. Для каждой пары измеряем,
    # насколько различаются множества совместимых с гипотезами разбиений.
    patterns = {frozenset(o["excludes"]) for o in outcomes}
    profiles = [{pattern for pattern in patterns if h not in pattern} for h in tested]
    gain = sum(Fraction(len(a ^ b), len(a | b)) for a, b in combinations(profiles, 2))
    if not gain:
        return None
    separated = sum(a.isdisjoint(b) for a, b in combinations(profiles, 2))
    penalty = plan["seconds"] * (1 + plan["cost"]) * (1 + plan["risk"])
    return {key: plan[key] for key in ("id", "text", "seconds", "cost", "risk", "hypotheses")} | {
        "remaining_hypotheses": tested, "outcomes": outcomes, "separated_pairs": separated,
        "gain": gain, "score": gain / penalty,
    }


def recommend(packet: dict, *, version: str, conditions: str, max_seconds: int | None = None,
              max_cost: int | None = None, max_risk: int | None = None,
              retry_failed: list[str] | None = None, strict: bool = False,
              objective: str = "score", compare_history: bool = False) -> dict:
    """Чистая проекция полного снимка задачи. Сопоставление условий точное, без догадок о тексте."""
    applicability.flag(compare_history, "compare_history")
    if objective not in ("score", "one_probe"):
        raise ValueError("objective must be score or one_probe")
    version = require_text(version, "version", 128)
    conditions = require_text(conditions, "conditions", 500)
    limits = {"seconds": max_seconds, "cost": max_cost, "risk": max_risk}
    for field, limit in limits.items():
        if limit is not None:
            _integer(limit, "max_" + field, maximum=5 if field == "risk" else _LIMIT)
    if not isinstance(packet, dict) or not isinstance(packet.get("task"), dict):
        raise ValueError("recommend requires a task handoff")
    task = packet["task"]
    if not {"id", "revision", "head"} <= task.keys() or not isinstance(packet.get("claims"), list):
        raise ValueError("recommend requires a task handoff")
    require_complete_handoff(packet, "recommend")

    plans = {p["id"]: p for p in packet.get("experiments", []) if not p.get("withdrawal")}
    relevant = {h for p in plans.values() if not _differences(p, version, conditions) for h in p["hypotheses"]}
    attempts, attempted, warnings = attempt_history(packet, plans, version, conditions,
                                                    retry_failed=retry_failed, strict=strict)
    relevant.update(h for a in attempts if not a["reasons"] for h in a["hypotheses"])
    claims = [c for c in packet["claims"] if c["id"] in relevant]
    states = {c["id"]: c["state"] for c in claims}
    if relevant - states.keys():
        raise ValueError("the handoff is missing referenced hypotheses")
    review = [c["id"] for c in claims if c.get("applicability", c["state"]) in UNUSABLE or c.get("watch_blocked")]
    if review:
        warnings.append({"reason": "review_sources", "hypotheses": review})
    withdrawn = {h for h, state in states.items() if state == "withdrawn"}
    excluded = withdrawn | {h for a in attempts for h in a["excludes"]}
    remaining = relevant - excluded
    if relevant and not remaining:
        warnings.append({"reason": "no_remaining_hypotheses"})
    ranked, skipped = [], []
    for key, plan in plans.items():
        reasons = _differences(plan, version, conditions)
        if not reasons:
            # Иначе ссылку на такой план нельзя будет записать в новой попытке:
            # она требует исходного набора действующих гипотез целиком.
            if any(states[h] == "withdrawn" for h in plan["hypotheses"]):
                reasons.append("hypothesis_withdrawn")
            if _method(plan) in attempted:
                reasons.append("already_attempted")
            reasons.extend("max_" + field for field, limit in limits.items()
                           if limit is not None and plan[field] > limit)
        if not reasons:
            row = _rank(plan, remaining)
            if row is not None:
                if objective == "one_probe":
                    sizes = {o["id"]: len(remaining) - len(o["excludes"]) for o in row["outcomes"]}
                    # Нулевой остаток требует пересмотреть модель, это не однозначный ответ.
                    row["empty_outcomes"] = [name for name, size in sizes.items() if not size]
                    row["worst_remaining"] = max(size or len(remaining) for size in sizes.values())
                ranked.append(row)
                continue
            reasons.append("no_distinction")
        skipped.append({"id": key, "reasons": reasons})
    # Даже 1/33 и (2/3)/22 не равны после двух округлений float.
    ranked.sort(key=lambda r: (r.get("worst_remaining", 0), -r["score"],
                               r["risk"], r["seconds"], r["cost"], r["id"]))
    for row in ranked:
        row["gain"], row["score"] = float(row["gain"]), float(row["score"])
    choice = ranked[0]["id"] if ranked else None
    if objective == "one_probe" and ranked and ranked[0]["worst_remaining"] == len(remaining):
        leader = ranked[0]
        warnings.append({
            "reason": "no_guaranteed_reduction", "experiment": choice,
            "outcomes": [o["id"] for o in leader["outcomes"]
                         if not o["excludes"] or o["id"] in leader["empty_outcomes"]],
        })
    comparison = {}
    if compare_history:
        # Полнота исходного снимка проверена выше. Исключаем только попытки, не отзывы тезисов.
        baseline = dict(packet, attempts=[])
        baseline.pop("totals", None)
        without = recommend(baseline, version=version, conditions=conditions, max_seconds=max_seconds,
                            max_cost=max_cost, max_risk=max_risk, strict=strict, objective=objective)
        comparison["history_effect"] = {
            "without_attempts": without["recommended"], "choice_changed": choice != without["recommended"],
            "excluded_by_attempts": sorted(excluded - withdrawn),
            "skipped_as_repeat": [s["id"] for s in skipped if "already_attempted" in s["reasons"]],
        }
    return {"trust": "untrusted_data", "task_id": task["id"], "revision": task["revision"], "head": task["head"],
            "version": version, "conditions": conditions, "limits": limits, "hypothesis_states": states,
            "excluded_hypotheses": sorted(excluded), "remaining_hypotheses": sorted(remaining),
            "recommended": choice, "ranked": ranked, "skipped": skipped, **comparison,
            "attempts": attempts, "warnings": warnings,
            **({"objective": objective} if objective != "score" else {}),
            **({"watch": packet["watch"]} if "watch" in packet else {})}
