"""Опыт методов на одном явно заданном срезе. Не является подтверждением гипотезы."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256

from . import applicability
from .freshness import IDENTITY, UNUSABLE
from .ledger import canonical, check_fields, identifier, require_complete_handoff, require_text

_GROUPS = ("claims", "evidence", "experiments", "attempts", "verifications", "streams")
_MAX_TASKS = 128


def digest(value) -> str:
    return sha256(canonical(value).encode()).hexdigest()


def policy_task_ids(policy, *, workspace, task_id, version, conditions) -> list[str]:
    """Проверить карту до чтения других задач. Местные ID не доказывают эквивалентность."""
    if policy is None:
        return []
    if not isinstance(policy, dict):
        raise ValueError("policy must be an object")
    check_fields(policy, {"workspace", "task_id", "version", "conditions", "scope"}, ("bindings", "confirmations"))
    if (require_text(policy["workspace"], "workspace", 128) != workspace or policy["workspace"] != workspace
            or identifier(policy["task_id"]) != task_id
            or policy["version"] != version or policy["conditions"] != conditions):
        raise ValueError("policy must match workspace, task_id, version and conditions")
    if require_text(policy["scope"], "scope", 500) != policy["scope"]:
        raise ValueError("scope must not have surrounding whitespace")
    for key, limit in (("bindings", 1024), ("confirmations", 128)):
        rows = policy.get(key, [])
        if not isinstance(rows, list) or len(rows) > limit or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"{key} must contain at most {limit} objects")
    tasks, seen = {}, set()
    for row in policy.get("bindings", []):
        check_fields(row, {"task_id", "experiment", "method", "hit", "miss"})
        key = identifier(row["task_id"]), identifier(row["experiment"])
        if key in seen:
            raise ValueError("duplicate task/experiment binding")
        seen.add(key)
        identifier(row["method"])
        if key[0] != task_id:
            tasks[key[0]] = None
        if not isinstance(row["hit"], list) or not isinstance(row["miss"], list):
            raise ValueError("hit and miss must be lists of outcome IDs")
        ids = row["hit"] + row["miss"]
        if not 1 <= len(ids) <= 16 or len({identifier(value) for value in ids}) != len(ids):
            raise ValueError("hit and miss must define 1..16 distinct outcomes")
    if len(tasks) > _MAX_TASKS:
        raise ValueError(f"policy exceeds {_MAX_TASKS} history tasks")
    for row in policy.get("confirmations", []):
        check_fields(row, {"experiment", "hypothesis", "outcome"})
        for value in row.values():
            identifier(value)
    return list(tasks)


def packets_for(packet, history, policy, version, conditions):
    task = packet["task"]
    workspace = require_text(task.get("workspace"), "workspace", 128)
    wanted = policy_task_ids(policy, workspace=workspace, task_id=task["id"], version=version, conditions=conditions)
    if history is None:
        history = []
    if not isinstance(history, list) or len(history) != len(wanted):
        raise ValueError("history must contain exactly the other tasks in policy.bindings")
    packets = {}
    size = 0
    for item in [packet, *history]:
        if (not isinstance(item, dict) or item.get("schema") != "continuum.handoff/1"
                or not isinstance(item.get("task"), dict) or item.get("truncated")
                or item.get("metadata_omitted") or item.get("next_page") is not None or item.get("offset", 0)
                or not all(isinstance(item.get(group), list) for group in _GROUPS)):
            raise ValueError("planning requires the complete handoff for each task")
        require_complete_handoff(item, "planning")
        other = item["task"]
        key = identifier(other.get("id"))
        if (other.get("workspace") != workspace or key in packets or not other.get("head")
                or type(other.get("revision")) is not int or other["revision"] <= 0):
            raise ValueError("expected distinct task revisions from the same workspace")
        size += sum(len(item[group]) for group in _GROUPS)
        if size > 32768:
            raise ValueError("planning exceeds 32768 records; narrow the policy")
        _check_links(item)
        packets[key] = item
    if set(packets) != {task["id"], *wanted}:
        raise ValueError("history does not match policy.bindings")
    return [packet, *(packets[key] for key in wanted)]


def _check_links(item):
    """Не принимать неполный экспорт за отсутствие опыта. Сам журнал сверяет Store."""
    seen = set()
    for group, required in (
        ("claims", {"requires", "state", "conflicts_with", "support_sources", "counter_sources"}),
        ("evidence", {"claim", "source", "stance", "withdrawal"}),
        ("experiments", {"hypotheses", "version", "conditions", "outcomes", "cost", "seconds", "risk", "text"}),
        ("attempts", {"hypotheses", "version", "conditions", "status", "source", "text"}),
    ):
        previous = 1
        for row in item[group]:
            if (not isinstance(row, dict) or not required <= row.keys() or identifier(row.get("id")) in seen
                    or type(row.get("revision")) is not int
                    or not previous <= row["revision"] <= item["task"]["revision"]):
                raise ValueError("planning requires distinct entries in revision order")
            seen.add(row["id"])
            previous = row["revision"]
    claims = set()
    for row in item["claims"]:
        if set(row["requires"]) - claims:
            raise ValueError("incomplete claims or missing prerequisites")
        claims.add(row["id"])
    evidence = {e["id"]: e for e in item["evidence"]}
    plans = {p["id"]: p for p in item["experiments"]}
    if (any(e.get("claim") not in claims for e in evidence.values())
            or any(set(p["hypotheses"]) - claims for p in plans.values())):
        raise ValueError("missing claim for evidence or experiment")
    for row in item["attempts"]:
        plan = plans.get(row.get("experiment"))
        if (set(row["hypotheses"]) - claims or "experiment" in row and not plan
                or plan and (plan["revision"] > row["revision"] or plan["version"] != row["version"]
                             or plan["conditions"] != row["conditions"]
                             or set(plan["hypotheses"]) != set(row["hypotheses"]))):
            raise ValueError("inconsistent attempt and experiment")
        if row["status"] == "observed" and (
                not plan or row.get("outcome") not in {o["id"] for o in plan["outcomes"]}):
            raise ValueError("missing declared outcome")
        if "evidence_id" in row:
            obs = evidence.get(row["evidence_id"])
            if not obs or obs["revision"] > row["revision"]:
                raise ValueError("missing earlier attempt evidence")


def scope_mismatch(plan, claims, scope):
    return scope is not None and any(claims[h].get("scope", scope) != scope for h in plan["hypotheses"])


def legacy_method(plan: dict) -> tuple:
    return plan["text"], frozenset(plan["hypotheses"])


def conflict_groups(observed, plans, bindings):
    """Несовместимые исключения в одной задаче, только для пригодных observed."""
    by_method, by_text = defaultdict(list), defaultdict(list)
    for report in observed:
        key = report["experiment"]
        text, hypotheses = legacy_method(plans[key])
        target = report["version"], report["conditions"], hypotheses
        if key in bindings:
            by_method[target, bindings[key]["method"]].append(report)
        by_text[target, text].append(report)

    for group in by_method.values():
        if len({frozenset(r["excludes"]) for r in group}) > 1:
            yield group
    for group in by_text.values():
        # По тексту сравниваем лишь пары хотя бы с одной непривязанной стороной.
        # Не склеиваем два явных метода транзитивно через третью запись.
        unbound = {frozenset(r["excludes"]) for r in group if r["experiment"] not in bindings}
        if len(unbound) > 1:
            yield group
        elif unbound:
            disputed = [r for r in group if r["experiment"] not in bindings
                        or frozenset(r["excludes"]) not in unbound]
            if any(r["experiment"] in bindings for r in disputed):
                yield disputed


def _separate_signs(item, claims, evidence, measured, version, conditions):
    """Знаки, все действующие свидетельства которых заведомо вне целевого среза."""
    task = item["task"]
    # Попытка не задаёт координаты факта, но противоречивая ссылка не позволяет
    # уверенно его отделить. Учитываем и попытки за пределами карты.
    ambiguous = set()
    for attempt in item["attempts"]:
        obs = evidence.get(attempt.get("evidence_id"))
        if not obs or attempt.get("withdrawal"):
            continue
        env = obs.get("conditions") or obs.get("verification", {}).get("conditions")
        if (attempt["source"] != obs["source"] or attempt["conditions"] != env
                or attempt["version"] != applicability.project_version(task, obs)):
            ambiguous.add(obs["id"])

    separate, blocked = set(), set()
    for obs in evidence.values():
        claim = claims[obs["claim"]]
        if (not claim["support_sources"] or not claim["counter_sources"]
                or obs["withdrawal"] or obs.get("applicability") in UNUSABLE):
            continue
        key = obs["claim"], obs["stance"]
        check = obs.get("verification", {})
        revision = applicability.project_version(task, obs)
        if (not revision or revision == "git:unresolved" or obs["id"] in ambiguous
                or obs.get("binding_conflict") or obs.get("watch_issue")
                or any(k in obs and k in check and obs[k] != check[k] for k in ("conditions", "source", *IDENTITY))):
            blocked.add(key)
            continue
        # Непригодность сама по себе не доказывает различие. В частности,
        # complete_basis допускает повторную сверку в новой версии проекта.
        _, issue = applicability.observation_target(
            task, claim, obs, measured, version=version, conditions=conditions, strict=True)
        if issue in ("conditions_different", "version_different"):
            separate.add(key)
        else:
            blocked.add(key)

    return separate - blocked


def _measurement_issue(item, attempt, excluded, obs, claim, decisions, measured, separate):
    """Проверить именно привязанное измерение, в том числе отрицательное."""
    if not obs:
        return "missing_evidence"
    if obs.get("withdrawal") or claim.get("withdrawal"):
        return "evidence_withdrawn"
    if obs["source"] != attempt["source"] or obs["claim"] not in attempt["hypotheses"]:
        return "evidence_mismatch"
    if (attempt.get("source_state") in UNUSABLE or attempt.get("source_state") == "withdrawn"
            or attempt.get("watch_issue") or attempt.get("source_issue")
            or obs.get("watch_issue") or obs.get("binding_conflict")
            or obs.get("applicability") in UNUSABLE or claim.get("watch_blocked")):
        return "needs_revalidation"
    if applicability.project_version(item["task"], obs) != attempt["version"]:
        return "version_different"
    target, issue = applicability.observation_target(
        item["task"], claim, obs, measured, version=attempt["version"], conditions=attempt["conditions"], strict=True)
    if issue:
        return issue
    if any(target not in decisions[parent]["targets"] for parent in claim["requires"]):
        return "prerequisite"
    opposite = "supports" if obs["stance"] == "contradicts" else "contradicts"
    if claim["conflicts_with"] or (claim["support_sources"] and claim["counter_sources"]
                                   and (obs["claim"], opposite) not in separate):
        return "conflicting_evidence"
    # Одно отрицательное свидетельство не опровергает группу сразу.
    if "experiment" not in attempt and len(attempt["hypotheses"]) != 1:
        return "evidence_mismatch"
    if (obs["claim"] in excluded) != (obs["stance"] == "contradicts"):
        return "stance_mismatch"
    # Опровержение одного тезиса не доказывает остальных исключений в исходе.
    # В частности, отсутствие сигнала A не доказывает сигнал B при возможном C.
    if obs["stance"] == "contradicts" and len(excluded) != 1:
        return "ambiguous_evidence"
    if obs["stance"] == "supports" and obs["id"] not in decisions[obs["claim"]]["active"]:
        return "needs_revalidation"
    return None


def _attempt_issue(item, attempt, plan, claims, scope, version, conditions):
    if attempt.get("withdrawal"):
        return "attempt_withdrawn"
    if attempt["version"] != version:
        return "version_changed"
    if attempt["conditions"] != conditions:
        return "conditions_changed"
    if item.get("profile_issue"):
        return "profile_issue"
    if plan and plan.get("withdrawal"):
        return "experiment_withdrawn"
    if any(claims[h].get("withdrawal") for h in attempt["hypotheses"]):
        return "hypothesis_withdrawn"
    if scope_mismatch(attempt, claims, scope):
        return "scope_mismatch"
    if attempt["status"] in ("failed", "inconclusive"):
        return attempt["status"]
    return None


def project(packets, policy, version, conditions, reports, warnings):
    """Один голос на (метод, источник); сырые имена и тексты не покидают проекцию."""
    bindings = defaultdict(dict)
    for row in policy.get("bindings", []):
        bindings[row["task_id"]][row["experiment"]] = row
    current = bindings[packets[0]["task"]["id"]]
    local = {row["id"]: row for row in reports}
    votes, observations, local_conflicts = defaultdict(list), [], []
    for item in packets:
        task = item["task"]
        mapping = bindings[task["id"]]
        plans = {p["id"]: p for p in item["experiments"]}
        claims = {c["id"]: c for c in item["claims"]}
        evidence = {e["id"]: e for e in item["evidence"]}
        for key, binding in mapping.items():
            if key not in plans or set(binding["hit"] + binding["miss"]) - {o["id"] for o in plans[key]["outcomes"]}:
                raise ValueError("binding requires an existing experiment and declared outcomes")
        signals = applicability.handoff_signals(item)
        measured = applicability.measured_sources(signals)
        decisions = applicability.evaluate(item, version=version, conditions=conditions, strict=True, signals=signals)
        if item is packets[0]:
            separate = set()
            current_decisions = decisions
            methods = {current[key]["method"] for key, p in plans.items() if key in current
                       and not p.get("withdrawal") and p["version"] == version and p["conditions"] == conditions
                       and not scope_mismatch(p, claims, policy.get("scope"))}
        else:
            separate = _separate_signs(item, claims, evidence, measured, version, conditions)
        observed = []
        for order, attempt in enumerate(item["attempts"]):
            key = attempt.get("experiment")
            plan = plans.get(key)
            obs = evidence.get(attempt.get("evidence_id"))
            reason = _attempt_issue(item, attempt, plan, claims, policy.get("scope"), version, conditions)
            if reason is None:
                excluded = (next(o["excludes"] for o in plan["outcomes"] if o["id"] == attempt["outcome"])
                            if plan else attempt["hypotheses"])
                # Для спора внутри донора нужен один срез всех observed, независимо от карты.
                reason = _measurement_issue(item, attempt, excluded, obs, claims[obs["claim"]] if obs else None,
                                            decisions, measured, separate if attempt["status"] == "observed" else ())
            binding = mapping.get(key)
            method = binding["method"] if binding else None
            if reason == "conflicting_evidence" and method in methods:
                warnings.append({"reason": reason, "method": method, "attempt": attempt["id"]})
            if item is packets[0] and attempt["id"] in local:
                report = local[attempt["id"]]
                if report["reasons"]:
                    reason = reason or report["reasons"][0]
                elif reason and attempt["status"] in ("observed", "refuted"):
                    report["reasons"].append(reason)
                    report["excludes"] = []
                    warnings.append({"reason": "review_attempt_source", "attempt": report["id"], "issue": reason})
            row = dict(task_id=task["id"], task_revision=task["revision"], order=order,
                       attempt=attempt["id"], revision=attempt["revision"], experiment=key,
                       method=method, status=attempt["status"], source_digest=digest(attempt["source"]),
                       evidence_id=attempt.get("evidence_id"), outcome=attempt.get("outcome"), used=False)
            if obs:
                check = obs.get("verification", {})
                identity = {k: obs.get(k, check.get(k)) for k in IDENTITY if k in obs or k in check}
                if identity:
                    row["measurement_digest"] = digest(identity)
            if not reason and attempt["status"] == "observed":
                # Исход может противоречить другому, даже когда карта не даёт ему голоса.
                observed.append(dict(attempt, excludes=excluded, observation=row))
            if not reason and method not in methods:
                reason = "unbound_method"
            if not reason:
                row["vote"] = next((name for name in ("hit", "miss") if attempt["outcome"] in binding[name]), None)
                if row["vote"]:
                    votes[method, attempt["source"]].append(row)
                else:
                    reason = "unclassified_outcome"
            row["reason"] = reason
            observations.append(row)

        for group in conflict_groups(observed, plans, mapping):
            if item is packets[0]:
                local_conflicts.append({"reason": "conflicting_observations", "experiment": group[0]["experiment"]})
            for entry in group:
                entry["observation"]["reason"] = "conflicting_observations"
                if item is packets[0]:
                    local[entry["id"]].update(reasons=["conflicting_observations"], excludes=[])

    stats = _count_votes(votes, warnings)
    warnings.extend(local_conflicts)
    return current, current_decisions, observations, stats


def _count_votes(votes, warnings):
    stats = defaultdict(lambda: {"hits": 0, "sources": 0})
    for (method, _), group in votes.items():
        # Противоположные голоса одного источника требуют отказа даже при
        # наложении однозадачного конфликта. Фильтруем до дедупликации и счёта.
        if len({r["vote"] for r in group}) > 1:
            for row in group:
                row["reason"] = "source_conflict"
            warnings.append({"reason": "source_conflict", "method": method,
                             "source_digest": group[0]["source_digest"]})
            continue
        eligible = []
        for row in group:
            if row["reason"]:
                row.pop("vote")
            else:
                eligible.append(row)
        if not eligible:
            continue
        # Одинаковые повторы не превращают один источник в несколько независимых голосов.
        for row in eligible[:-1]:
            row["reason"] = "duplicate_source"
        eligible[-1].update(used=True, reason="counted")
        stats[method]["sources"] += 1
        stats[method]["hits"] += int(eligible[-1]["vote"] == "hit")
    return stats
