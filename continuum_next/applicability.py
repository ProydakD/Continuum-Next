"""Пригодность в одной проекции журнала. Не меняет историческую оценку Ledger."""
from __future__ import annotations

from collections import defaultdict

from .freshness import IDENTITY, UNUSABLE
from .ledger import require_text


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


def evaluate(packet: dict, *, version: str | None = None, conditions: str | None = None,
             strict: bool = False, signals=(), legacy_selection: bool = False) -> dict:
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
    measured = measured_sources(signals)
    evidence = defaultdict(list)
    for obs in packet["evidence"]:
        evidence[obs["claim"]].append(obs)
    rows = {}
    for claim in packet["claims"]:
        key = claim["id"]
        complete = complete_basis(task, claim)
        reasons, path, issues = [], [key], {}
        if claim["state"] != "supported":
            reasons.append(claim["state"])
        if claim.get("watch_blocked"):
            reasons.append("watch_unconfirmed")
        candidates = {}
        for obs in evidence[key]:
            if (obs["withdrawal"] or obs.get("watch_issue") or obs.get("binding_conflict")
                    or obs.get("applicability") in UNUSABLE or obs["stance"] != "supports"):
                continue
            check = obs.get("verification", {})
            env = obs.get("conditions") or check.get("conditions")
            revision = project_version(task, obs)
            identity = {k: obs.get(k, check.get(k)) for k in IDENTITY if k in obs or k in check}
            if claim.get("origin_unresolved"):
                issues[obs["id"]] = "origin_unresolved"
            elif not env and (strict or conditions or not legacy_selection):
                issues[obs["id"]] = "conditions_unknown"
            elif conditions and env != conditions:
                issues[obs["id"]] = "conditions_different"
            elif complete and (not identity or measured.get((obs["source"], env)) != identity):
                issues[obs["id"]] = "basis_unconfirmed"
            elif strict and not identity:
                issues[obs["id"]] = "source_identity_unknown"
            elif version == "git:unresolved" or (not complete and not revision and (version or strict)):
                issues[obs["id"]] = "version_unknown"
            elif not complete and version and revision != version:
                issues[obs["id"]] = "version_different"
            else:
                candidates[obs["id"]] = (env, version if complete else revision)
        targets = set(candidates.values())
        if not targets and version and not complete and not evidence[key] and task.get("version") != version:
            reasons.append("version_different" if task.get("version") else "version_unknown")
        if not targets and claim["state"] == "supported":
            reasons.extend(dict.fromkeys(issues.values()))
            reasons.append("no_matching_observation")
        for parent in claim["requires"]:
            previous = rows[parent]
            if not previous["usable"]:
                reasons.append("prerequisite")
                path.extend(previous["example_path"])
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
                         issues=issues, complete_basis=complete, targets=targets if not reasons else set())
    return rows
