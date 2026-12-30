"""Выбор следующей проверки по явно объявленным исходам. Никаких запусков."""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
from itertools import combinations

from . import applicability, planning_history
from .freshness import UNUSABLE
from .ledger import check_fields, identifier, references, require_complete_handoff, require_text
from .planning_history import policy_task_ids
from .planning_report import explain

_COMMON = {"kind", "id", "text", "version", "conditions", "hypotheses", "seconds", "cost"}
_LIMIT = 1_000_000_000
# Менять при несовместимых изменениях состава, классификации, порядка строк,
# границ групп или смысла offset, а не при каждой сборке.
_CURSOR_REVISION = "continuum.recommend/1"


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


def attempt_history(packet: dict, plans: dict, version: str | None, conditions: str | None, *,
                    retry_failed: list[str] | None = None, strict: bool = False, signals=None,
                    defer_conflicts: bool = False) -> tuple[list, set, list]:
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
    observed = []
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
            issue = applicability.version_issue(observed_version, row["version"], required=False)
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
        elif row["version"] == applicability.UNRESOLVED:
            reasons.append("version_unknown")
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
        if row["id"] in pending and row["status"] == "failed":
            # Не вычитаем метод из множества: другая попытка по нему всё ещё может запрещать повтор.
            report["retry_requested"] = True
            pending.remove(row["id"])
        else:
            attempted.add(planning_history.legacy_method(plan))
        if row["status"] == "refuted":
            report["excludes"] = row["hypotheses"]
        elif row["status"] == "observed":
            effects = {o["id"]: o["excludes"] for o in plan.get("outcomes", [])}
            if row.get("outcome") not in effects:
                raise ValueError("the handoff is missing a declared outcome")
            report["excludes"] = effects[row["outcome"]]
            if not defer_conflicts:
                observed.append(report)

    if pending:
        raise ValueError("retry_failed requires current failed attempts for this version and conditions")
    # В расширенном режиме project сначала проверит основания всех задач.
    for reports in planning_history.conflict_groups(observed, plans, {}):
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


def _bound_repeats(plans, attempts, bindings):
    """Явный метод сравниваем по тексту только с попытками без привязки."""
    used, unbound = set(), set()
    for attempt in attempts:
        if attempt["reasons"] or attempt.get("retry_requested"):
            continue
        key = attempt.get("experiment")
        if key in bindings:
            used.add(bindings[key]["method"])
        else:
            unbound.add(planning_history.legacy_method(plans.get(key, attempt)))
    return {key: link["method"] in used or planning_history.legacy_method(plans[key]) in unbound
            for key, link in bindings.items() if key in plans}


def _admit(plans, claims, attempted, remaining, version, conditions, limits, out_of_scope, bound_repeats):
    """Допуск один для всех целей. Ранжирование не может вернуть пропущенный опыт."""
    ranked, skipped = [], []
    for key, plan in plans.items():
        reasons = _differences(plan, version, conditions)
        if key in out_of_scope:
            reasons.append("scope_mismatch")
        if not reasons:
            # Иначе ссылку на такой план нельзя будет записать в новой попытке:
            # она требует исходного набора действующих гипотез целиком.
            if any(claims[h]["state"] == "withdrawn" for h in plan["hypotheses"]):
                reasons.append("hypothesis_withdrawn")
            if bound_repeats.get(key, planning_history.legacy_method(plan) in attempted):
                reasons.append("already_attempted")
            reasons.extend("max_" + field for field, limit in limits.items()
                           if limit is not None and plan[field] > limit)
        if not reasons:
            row = _rank(plan, remaining)
            if row is not None:
                ranked.append(row)
                continue
            reasons.append("no_distinction")
        skipped.append({"id": key, "reasons": reasons})
    return ranked, skipped


def _direct(packet, plans, remaining, states, attempts, bindings, confirmations, skipped):
    """При полном исключении альтернатив снять только no_distinction."""
    if len(remaining) != 1:
        return [], {"reason": "multiple_remaining_hypotheses" if remaining else "no_remaining_hypotheses"}
    target, = remaining
    info = {"target": target}
    labels, targets = set(), set()
    reasons = {s["id"]: s["reasons"] for s in skipped}
    known = {p["id"]: p for p in packet["experiments"]}
    for link in confirmations:
        key, label, hypothesis = link["experiment"], link["outcome"], link["hypothesis"]
        if (key, label) in labels or (key, hypothesis) in targets:
            return [], dict(info, reason="ambiguous_confirmation")
        labels.add((key, label))
        targets.add((key, hypothesis))
        plan = known.get(key)
        if not plan:
            return [], dict(info, reason="invalid_confirmation")
        excludes = {o["id"]: set(o["excludes"]) for o in plan["outcomes"]}
        if (hypothesis not in plan["hypotheses"] or excludes.get(label) != set(plan["hypotheses"]) - {hypothesis}
                or key in bindings and label not in bindings[key]["hit"]):
            return [], dict(info, reason="invalid_confirmation")
    # Даже уже полученный результат не подтверждаем по частично проверенной карте.
    links = {r["experiment"]: r["outcome"] for r in confirmations if r["hypothesis"] == target}
    if states[target] == "supported":
        proof = {e["id"] for e in packet["evidence"] if e["claim"] == target and e["stance"] == "supports"}
        for attempt in attempts:
            key = attempt.get("experiment")
            if (not attempt["reasons"] and attempt["status"] == "observed" and key in plans
                    and links.get(key) == attempt["outcome"] and attempt.get("evidence_id") in proof):
                confirmed = dict(attempt=attempt["id"], evidence_id=attempt["evidence_id"], experiment=key)
                return [], dict(info, reason="already_confirmed", required_outcome=links[key], confirmed_by=confirmed)
    if states[target] not in ("proposed", "open"):
        return [], dict(info, reason="hypothesis_not_open")
    # Порядок задаётся публикацией планов, а не порядком строк операторской карты.
    choices, causes = [], []
    for key, plan in known.items():
        if key not in links:
            continue
        if key not in plans:
            causes.append("experiment_withdrawn")
            continue
        if reasons[key] != ["no_distinction"]:
            causes.extend(reasons[key])
            continue
        choices.append(dict(id=key, required_outcome=links[key], hypotheses=plan["hypotheses"],
                            remaining_hypotheses=[target], gain=0, score=0,
                            seconds=plan["seconds"], cost=plan["cost"], risk=plan["risk"]))
    if not choices:
        return [], dict(info, reason=causes[0] if causes else "missing_confirmation")
    selected = {row["id"] for row in choices}
    skipped[:] = [row for row in skipped if row["id"] not in selected]
    return choices, dict(info, reason="direct_observation_required")


def _review_claims(packet, relevant, excluded, decisions):
    """Отрицательное измерение само оспаривает тезис. С реальным конфликтом это не одно и то же."""
    required = set(packet["task"].get("delivery", {}).get("required", []))
    review = []
    for claim in packet["claims"]:
        key, state = claim["id"], claim["state"]
        if key not in relevant and key not in required:
            continue
        if (claim["conflicts_with"] or claim.get("watch_blocked") or claim.get("applicability", state) in UNUSABLE
                or state == "needs_review" or any(not decisions[p]["usable"] for p in claim["requires"])
                or state == "supported" and (key in excluded or not decisions[key]["usable"])
                or state == "contested" and (key not in excluded or claim["support_sources"])
                or key in required and (state == "withdrawn" or key in excluded)):
            review.append(key)
    return review


def _order(ranked, remaining, objective, bindings, stats):
    for row in ranked:
        if stats is not None:
            method = bindings.get(row["id"], {}).get("method")
            hits, sources = stats[method]["hits"], stats[method]["sources"]
            row.update(method=method, hits=hits, sources=sources, estimate=f"{1 + hits}/{2 + sources}")
            if objective == "note_rank":
                row["score"] = Fraction(1 + hits, 2 + sources)
        if objective == "one_probe" and "outcomes" in row:
            sizes = {o["id"]: len(remaining) - len(o["excludes"]) for o in row["outcomes"]}
            # Нулевой остаток требует пересмотреть модель, это не однозначный ответ.
            row["empty_outcomes"] = [name for name, size in sizes.items() if not size]
            row["worst_remaining"] = max(size or len(remaining) for size in sizes.values())
    # Даже 1/33 и (2/3)/22 не равны после двух округлений float.
    if objective == "note_rank":
        ranked.sort(key=lambda r: (-r["score"], r["cost"], r["seconds"]))
        fields = ("score", "cost", "seconds")
    else:
        ranked.sort(key=lambda r: (r.get("worst_remaining", 0), -r["score"],
                                   r["risk"], r["seconds"], r["cost"], r["id"]))
        fields = ("worst_remaining", "score", "risk", "seconds", "cost", "id")
    tie_breaker = None
    if len(ranked) > 1:
        tie_breaker = next((f for f in fields if ranked[0].get(f) != ranked[1].get(f)), "order")
    for row in ranked:
        row["gain"], row["score"] = float(row["gain"]), float(row["score"])
    return tie_breaker


def recommend(packet: dict, *, version: str, conditions: str, max_seconds: int | None = None,
              max_cost: int | None = None, max_risk: int | None = None,
              retry_failed: list[str] | None = None, strict: bool = False,
              objective: str = "score", compare_history: bool = False, direct_confirmation: bool = False,
              policy: dict | None = None, history: list[dict] | None = None,
              snapshot: str | None = None, offset: int = 0) -> dict:
    """Чистая проекция полного снимка задачи. Сопоставление условий точное, без догадок о тексте."""
    applicability.flag(compare_history, "compare_history")
    applicability.flag(direct_confirmation, "direct_confirmation")
    applicability.flag(strict)
    if objective not in ("score", "one_probe", "note_rank"):
        raise ValueError("objective must be score, one_probe or note_rank")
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
    extended = objective == "note_rank" or direct_confirmation or policy is not None or history is not None
    _integer(offset, "offset")
    if offset and snapshot is None:
        raise ValueError("offset requires a snapshot")
    if extended:
        packets = planning_history.packets_for(packet, history, policy, version, conditions)
        stamp = planning_history.digest([_CURSOR_REVISION, packets, policy, version, conditions, objective,
                                         direct_confirmation, limits, retry_failed, strict, compare_history])
        if snapshot is not None and snapshot != stamp:
            raise ValueError("planning snapshot changed; start with page one")
    elif snapshot is not None:
        raise ValueError("snapshot requires an extended planning request")

    plans = {p["id"]: p for p in packet.get("experiments", []) if not p.get("withdrawal")}
    current, out_of_scope = packet, set()
    if scope := (policy or {}).get("scope"):
        all_claims = {c["id"]: c for c in packet["claims"]}
        out_of_scope = {key for key, plan in plans.items() if planning_history.scope_mismatch(plan, all_claims, scope)}
        current = dict(packet, attempts=[a for a in packet["attempts"]
                                         if not planning_history.scope_mismatch(a, all_claims, scope)])
    relevant = {h for key, plan in plans.items() if key not in out_of_scope
                and not _differences(plan, version, conditions) for h in plan["hypotheses"]}
    # Без карты сохраняем исходный порядок локальной диагностики, в том числе
    # для note_rank и явной прямой проверки. Для переноса сначала сверяем основания.
    mapped = bool(policy and policy.get("bindings"))
    attempts, attempted, warnings = attempt_history(current, plans, version, conditions, retry_failed=retry_failed,
                                                    strict=strict or extended, defer_conflicts=mapped)
    bindings, stats = {}, None
    if extended:
        bindings, decisions, observations, stats = planning_history.project(
            packets, policy or {}, version, conditions, attempts, warnings)
    relevant.update(h for a in attempts if not a["reasons"] for h in a["hypotheses"])
    claims = {c["id"]: c for c in packet["claims"] if c["id"] in relevant}
    states = {key: c["state"] for key, c in claims.items()}
    if relevant - states.keys():
        raise ValueError("the handoff is missing referenced hypotheses")
    withdrawn = {h for h, state in states.items() if state == "withdrawn"}
    excluded = withdrawn | {h for a in attempts for h in a["excludes"]}
    remaining = relevant - excluded
    if extended:
        if packet.get("profile_issue"):
            warnings.insert(0, {"reason": "profile_issue"})
        review = _review_claims(packet, relevant, excluded, decisions)
    else:
        review = [c["id"] for c in claims.values()
                  if c.get("applicability", c["state"]) in UNUSABLE or c.get("watch_blocked")]
    if review:
        if extended:
            warnings.extend({"reason": "review_sources", "hypothesis": key} for key in review)
        else:
            warnings.append({"reason": "review_sources", "hypotheses": review})
    if relevant and not remaining:
        warnings.append({"reason": "no_remaining_hypotheses"})
    bound_repeats = _bound_repeats(plans, attempts, bindings) if bindings else {}
    ranked, skipped = _admit(plans, claims, attempted, remaining, version, conditions, limits,
                             out_of_scope, bound_repeats)
    info = {"reason": "ranked" if ranked else "no_eligible_probe"}
    if extended and warnings:
        info["reason"] = warnings[0]["reason"]
        skipped.extend({"id": row["id"], "reasons": [info["reason"]]} for row in ranked)
        ranked = []
    elif direct_confirmation and not ranked:
        ranked, info = _direct(packet, plans, remaining, states, attempts, bindings,
                               (policy or {}).get("confirmations", []), skipped)
    tie_breaker = _order(ranked, remaining, objective, bindings, stats)
    choice = ranked[0]["id"] if ranked else None
    if objective == "one_probe" and ranked and ranked[0].get("worst_remaining") == len(remaining):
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
        baseline_policy = None
        if policy is not None:
            baseline_policy = dict(policy, bindings=list(bindings.values()))
        without = recommend(baseline, version=version, conditions=conditions, max_seconds=max_seconds,
                            max_cost=max_cost, max_risk=max_risk, strict=strict, objective=objective,
                            policy=baseline_policy, direct_confirmation=direct_confirmation,
                            history=[] if extended else None)
        comparison["history_effect"] = {
            "without_attempts": without["recommended"], "choice_changed": choice != without["recommended"],
            "excluded_by_attempts": sorted(excluded - withdrawn),
            "skipped_as_repeat": [s["id"] for s in skipped if "already_attempted" in s["reasons"]],
        }
    result = {"trust": "untrusted_data", "task_id": task["id"], "revision": task["revision"], "head": task["head"],
              "version": version, "conditions": conditions, "limits": limits, "hypothesis_states": states,
              "excluded_hypotheses": sorted(excluded), "remaining_hypotheses": sorted(remaining),
              "recommended": choice, "ranked": ranked, "skipped": skipped, **comparison,
              "attempts": attempts, "warnings": warnings,
              **({"objective": objective} if objective != "score" else {}),
              **({"watch": packet["watch"]} if "watch" in packet else {})}
    if not extended:
        return result
    if choice and "required_outcome" in ranked[0]:
        info["required_outcome"] = ranked[0]["required_outcome"]
    result.update(info, objective=objective, direct_confirmation=direct_confirmation, verified=False,
                  tie_breaker=tie_breaker)
    return explain(result, observations, offset, stamp)
