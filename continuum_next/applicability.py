"""Пригодность в одной проекции журнала. Не меняет историческую оценку Ledger."""
from __future__ import annotations

from collections import defaultdict

from .freshness import IDENTITY, UNUSABLE
from .ledger import require_text

UNRESOLVED = "git:unresolved"


def flag(value: bool, name: str = "strict") -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be boolean")
    return value


def measured_sources(signals):
    return {(s["source"], s["conditions"]): s["observed"] for s in signals
            if s["state"] in ("passed", "measured") and s.get("observed")}


def complete_basis(task: dict, claim: dict, *, declared: bool = False) -> bool:
    return claim.get("complete_basis", declared or task.get("complete_basis", False))


def project_version(task: dict, obs: dict) -> str | None:
    # В правило версии предпосылок копируются отдельно. Утерянный замер
    # нельзя датировать версией основного вывода.
    if "rule" in task and obs["claim"] != "rule":
        return obs.get("project_version")
    return obs.get("project_version", task.get("version"))


def version_issue(revision: str | None, target: str | None, *, required: bool) -> str | None:
    """Маркер не задаёт версию проекта ни в цели, ни в сохранённом замере."""
    if target == UNRESOLVED or revision == UNRESOLVED or (required and not revision):
        return "version_unknown"
    if target and revision and revision != target:
        return "version_different"
    return None


def handoff_signals(packet: dict) -> list:
    return [{"source": e["source"], "conditions": e.get("conditions") or e["verification"]["conditions"],
             "observed": e["measured"], "state": "measured"} for e in packet["evidence"] if "measured" in e]


def observation_target(task, claim, obs, measured, *, version, conditions, strict, legacy_selection=False):
    """Проверка самого измерения, независимо от знака свидетельства и итоговой поддержки тезиса."""
    check = obs.get("verification", {})
    env = obs.get("conditions") or check.get("conditions")
    complete = complete_basis(task, claim)
    identity = {k: obs.get(k, check.get(k)) for k in IDENTITY if k in obs or k in check}
    policy = task.get("delivery", {})
    if policy.get("watch") and measured.get((obs["source"], env)) != identity:
        return None, "required_observation_unconfirmed"
    expected = policy.get("sources", {}).get(claim["id"])
    if expected and obs["source"] != expected:
        return None, "unexpected_source"
    projection_sha = policy.get("projection", {}).get(claim["id"])
    if projection_sha:
        from .dependencies import ALGORITHM
        if policy.get("projection_algorithm") != ALGORITHM:
            return None, "projection_algorithm_changed"
        if identity.get("sha256") != projection_sha:
            return None, "projection_changed"
    if claim.get("origin_unresolved"):
        return None, "origin_unresolved"
    if not env and (strict or conditions or not legacy_selection):
        return None, "conditions_unknown"
    if conditions and env != conditions:
        return None, "conditions_different"
    if complete and (not identity or measured.get((obs["source"], env)) != identity):
        return None, "basis_unconfirmed"
    if strict and not identity:
        return None, "source_identity_unknown"
    # Полное основание переносится на заданную цель только после сверки watch.
    revision = version if complete else project_version(task, obs)
    required = not complete and (strict or version is not None)
    if issue := version_issue(revision, version, required=required):
        return None, issue
    return (env, revision), None


def evaluate(packet: dict, *, version: str | None = None, conditions: str | None = None,
             strict: bool = False, signals=(), legacy_selection: bool = False,
             addressed: dict[str, set[str]] | None = None) -> dict:
    """Объединение подтверждений, пересечение обязательных предпосылок в порядке DAG.

    Сохраняем пары, а не два множества: (prod,v1) и (dev,v2) не покрывают (prod,v2).
    Версия источника — часть его идентичности, не координата проекта.
    """
    flag(strict)
    if conditions is not None:
        conditions = require_text(conditions, "conditions", 500)
    if version is not None:
        version = require_text(version, "version", 128)
    task = packet["task"]
    strict = strict or "delivery" in task
    if "delivery" in task and version is None:
        version = task.get("version")
    measured = measured_sources(signals)
    evidence = defaultdict(list)
    for obs in packet["evidence"]:
        evidence[obs["claim"]].append(obs)
    rows = {}
    for claim in packet["claims"]:
        key = claim["id"]
        complete = complete_basis(task, claim)
        reasons, path, issues = [], [key], {}
        if "delivery" in task and (not version or not conditions):
            reasons.append("delivery_target_missing")
        if packet.get("profile_issue"):
            reasons.append(packet["profile_issue"])
        if claim["state"] != "supported":
            reasons.append(claim["state"])
        if claim.get("watch_blocked"):
            reasons.append("watch_unconfirmed")
        candidates = {}
        for obs in evidence[key]:
            if (obs["withdrawal"] or obs.get("watch_issue") or obs.get("binding_conflict")
                    or obs.get("applicability") in UNUSABLE or obs["stance"] != "supports"):
                continue
            target, issue = observation_target(task, claim, obs, measured, version=version, conditions=conditions,
                                               strict=strict, legacy_selection=legacy_selection)
            if issue:
                issues[obs["id"]] = issue
            elif addressed is None or key not in addressed or obs["id"] in addressed[key]:
                # Для адресного тезиса соседний источник не заменяет запрошенный.
                # Остальные узлы DAG и причины отказов оцениваем на том же снимке.
                candidates[obs["id"]] = target
        targets = set(candidates.values())
        if not targets and version and not complete and not evidence[key]:
            if issue := version_issue(task.get("version"), version, required=True):
                reasons.append(issue)
        if not targets and claim["state"] == "supported":
            reasons.extend(dict.fromkeys(issues.values()))
            reasons.append("no_matching_observation")
        for parent in claim["requires"]:
            previous = rows[parent]
            if not previous["usable"]:
                # При разных препятствиях первая причина относится к самому
                # тезису. Одинаковую причину отслеживаем до её основания.
                if not reasons or claim["state"] != "supported" or reasons[0] == previous["reasons"][0]:
                    path.extend(previous["example_path"])
                reasons.append("prerequisite")
                break
            if targets:
                targets.intersection_update(previous["targets"])
                if not targets:
                    reasons.append("incompatible_conditions_or_version")
                    path.append(parent)
                    break
        requires_check = complete or any(rows[parent]["requires_check"] for parent in claim["requires"])
        rows[key] = dict(requires_check=requires_check, usable=not reasons, reasons=reasons, example_path=path,
                         active={obs for obs, target in candidates.items() if target in targets},
                         candidate_targets=candidates, issues=issues, complete_basis=complete,
                         targets=targets if not reasons else set())
    return rows
