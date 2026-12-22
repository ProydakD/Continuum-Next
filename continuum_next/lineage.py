"""Проверка живого происхождения правила без изменения независимой публикации."""
from __future__ import annotations

from . import applicability, rules
from .ledger import require_text
from .store import IntegrityError


def _next_reference(task, claim, evidence):
    origin = task.get("rule", {}).get("origin")
    if not origin or (claim, evidence) == ("rule", "primary"):
        return origin
    # В качестве источника правила могла выступать копия предпосылки, не primary.
    basis = origin.get("basis", {})
    if claim not in basis or evidence not in basis:
        raise IntegrityError("cannot map the copied observation to its origin")
    return {**origin, "claim": basis[claim], "evidence": basis[evidence]}


def _step(recorded, current, claim, evidence, decisions):
    old, live = recorded["task"], current["task"]
    original = next((e for e in recorded["evidence"] if e["id"] == evidence), None)
    if not original or original["claim"] != claim or original["stance"] != "supports":
        raise IntegrityError("recorded origin does not match the supporting observation")
    obs = next((e for e in current["evidence"] if e["id"] == evidence), None)
    row = decisions.get(claim)
    if live.get("rule", {}).get("retired"):
        reasons = ["retired"]
    elif not row or not obs or obs["revision"] != original["revision"] or obs["claim"] != claim:
        # Повторная публикация правила использует те же ID rule и primary.
        reasons = ["replaced"]
    elif obs["withdrawal"]:
        reasons = ["observation_withdrawn"]
    elif not row["usable"]:
        reasons = row["reasons"]
    elif evidence not in row["active"]:
        reasons = [row["issues"].get(evidence, "observation_inactive")]
    else:
        reasons = []
    return dict(task_id=old["id"], claim=claim, evidence=evidence, recorded_revision=old["revision"],
                recorded_head=old["head"], current_revision=live["revision"], current_head=live["head"],
                changed=old["head"] != live["head"], usable=not reasons, reasons=reasons)


def _common_basis(recorded, claim, decisions, incoming):
    """Переносим пересечение через все публикации, а не только через последнюю пару."""
    parents = {row["id"]: row["requires"] for row in recorded["claims"]}
    pending = list(parents[claim])
    seen = set()
    outgoing = {}
    origin = recorded["task"].get("rule", {}).get("origin")
    while pending:
        parent = pending.pop()
        if parent in seen:
            continue
        seen.add(parent)
        pending.extend(parents[parent])
        shared = decisions[parent]["active"]
        if incoming is not None:
            shared = shared.intersection(incoming.get(parent, ()))
        if not shared:
            return {}, parent
        if origin:
            basis = origin.get("basis", {})
            if parent not in basis or not shared.issubset(basis):
                raise IntegrityError("cannot map prerequisite evidence to its origin")
            outgoing[basis[parent]] = {basis[obs] for obs in shared}
    return outgoing, None


def chain(store, conn, current, decisions, *, version, conditions, strict, signals, pending):
    workspace = current["task"]["workspace"]
    recorded = current
    claim, evidence = "rule", "primary"
    steps = []
    incoming = None
    continuous = True
    while True:
        step = _step(recorded, current, claim, evidence, decisions)
        continuous = continuous and step["usable"]
        if continuous:
            incoming, lost = _common_basis(recorded, claim, decisions, incoming)
            if lost:
                step["basis_break"] = lost
                continuous = False
        steps.append(step)
        task = recorded["task"]
        ref = _next_reference(task, claim, evidence)
        if not ref:
            break
        prior, ledger = store._read(conn, ref["task_id"], workspace, ref["revision"])
        if prior["head"] != ref["head"] or prior["updated_seq"] >= task["updated_seq"]:
            raise IntegrityError("origin does not refer to an earlier matching revision")
        recorded = ledger.packet(prior)
        current = store._packet(conn, workspace, prior["id"], pending)
        claim, evidence = ref["claim"], ref["evidence"]
        store._restrict_context(conn, current, signals)
        decisions = applicability.evaluate(current, version=version, conditions=conditions,
                                            strict=strict, signals=signals)
    return steps, continuous


def summarize(steps, continuous):
    result = dict(usable_with_origin=continuous, origin_steps=len(steps))
    if not continuous:
        step = next(s for s in steps if not s["usable"] or "basis_break" in s)
        result["origin_issue"] = dict(task_id=step["task_id"], claim=step.get("basis_break", step["claim"]),
                                      reason="basis_break" if "basis_break" in step else step["reasons"][0])
    return result


def trace(store, key, workspace, *, version, conditions, strict):
    version = require_text(version, "version", 128)
    conditions = require_text(conditions, "conditions", 500)
    task_id = rules.task_id(workspace, key)
    signals = store._observe()
    with store._tx() as conn:
        pending, watch = store._pending(conn, workspace, signals)
        current = store._packet(conn, workspace, task_id, pending)
        store._restrict_context(conn, current, signals)
        decisions = applicability.evaluate(current, version=version, conditions=conditions,
                                            strict=strict, signals=signals)
        steps, continuous = chain(store, conn, current, decisions, version=version, conditions=conditions,
                                  strict=strict, signals=signals, pending=pending)
        return dict(schema="continuum.rule-trace/1", trust="untrusted_data", workspace=workspace,
                    key=key, version=version, conditions=conditions, strict=strict,
                    steps=steps, usable=steps[0]["usable"], usable_with_origin=continuous,
                    **({"watch": watch} if watch else {}))
