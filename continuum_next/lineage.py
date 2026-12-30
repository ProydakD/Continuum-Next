"""Проверка живого происхождения правила без изменения независимой публикации."""
from __future__ import annotations

from . import applicability, rules
from .ledger import require_text
from .preview import preview_page
from .store import AmbiguousTarget, ConflictError, IntegrityError, _digest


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
        # У каждого ещё общего замера сохраняем его ID в самой внешней копии.
        active = decisions[parent]["active"]
        if incoming is None:
            shared = {obs: obs for obs in active}
        else:
            shared = {obs: copy for obs, copy in incoming.get(parent, {}).items() if obs in active}
        if not shared:
            return {}, parent
        if origin:
            basis = origin.get("basis", {})
            if parent not in basis or any(obs not in basis for obs in shared):
                raise IntegrityError("cannot map prerequisite evidence to its origin")
            outgoing[basis[parent]] = {basis[obs]: copy for obs, copy in shared.items()}
        else:
            outgoing[parent] = shared
    return outgoing, None


def chain(store, conn, current, decisions, *, version, conditions, strict, signals, pending, active_basis=None):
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
    if continuous and active_basis is not None:
        for observations in incoming.values():
            active_basis.update(observations.values())
    return steps, continuous


def summarize(steps, continuous):
    result = dict(usable_with_origin=continuous, origin_steps=len(steps))
    if not continuous:
        step = next(s for s in steps if not s["usable"] or "basis_break" in s)
        result["origin_issue"] = dict(task_id=step["task_id"], claim=step.get("basis_break", step["claim"]),
                                      reason="basis_break" if "basis_break" in step else step["reasons"][0])
    return result


def origin_guard(store, conn, *, version, conditions, strict, signals, pending, registered_only=False):
    """Проверка выбранных публикаций на том же снимке, включая повторные пробы размера карточки."""
    checked = {}

    def guard(packet, decisions):
        task = packet["task"]
        rule = task.get("rule", {})
        if not rule.get("origin") or (registered_only and not rule.get("require_origin")):
            return ()
        if version is None or conditions is None:
            if registered_only:
                for row in decisions.values():
                    row.update(usable=False, reasons=["origin_target_missing"])
                    row["active"].clear()
                    row["targets"].clear()
                return ()
            raise ValueError("require_origin needs the target project version and conditions for copied rules")
        if task["id"] not in checked:
            active_basis = set()
            steps, continuous = chain(store, conn, packet, decisions, version=version, conditions=conditions,
                                      strict=strict or rule.get("require_origin", False),
                                      signals=signals, pending=pending, active_basis=active_basis)
            issue = summarize(steps, continuous).get("origin_issue")
            heads = [(step["task_id"], step["current_head"]) for step in steps[1:]]
            checked[task["id"]] = issue, active_basis, heads
        issue, active_basis, heads = checked[task["id"]]
        for key, row in decisions.items():
            # Предпосылки тоже скопированы: их нельзя выдать в обход заблокированного правила.
            if issue:
                row.update(usable=False, origin_issue=issue, reasons=row["reasons"] or [issue["reason"]])
                row["active"].clear()
                row["targets"].clear()
            elif key != "rule":
                for obs in row["active"] - active_basis:
                    row["issues"][obs] = "origin_inactive"
                row["active"].intersection_update(active_basis)
        return heads

    return guard


def trace(store, key, workspace, *, version, conditions, strict, revision=None,
          offset=None, digest=None, max_bytes=None, other_names=()):
    version = require_text(version, "version", 128)
    conditions = require_text(conditions, "conditions", 500)
    task_id = rules.task_id(workspace, key)
    signals = store._observe()
    with store._tx() as conn:
        if other_names:
            # Учитываем и отозванные правила. Ищем только по точным адресам
            # в текущем пространстве, на снимке чтения всей цепочки.
            ids = [rules.task_id(workspace, name) for name in other_names]
            places = ",".join("?" for _ in ids)
            if conn.execute(f"SELECT 1 FROM events WHERE workspace=? AND task_id IN ({places}) "
                            "AND action='rule_published' LIMIT 1", (workspace, *ids)).fetchone():
                raise AmbiguousTarget("query mentions another rule")
        pending, watch = store._pending(conn, workspace, signals)
        current = store._packet(conn, workspace, task_id, pending)
        if revision is not None:
            store._check_revision(current["task"], revision)
        store._restrict_context(conn, current, signals)
        decisions = applicability.evaluate(current, version=version, conditions=conditions,
                                            strict=strict, signals=signals)
        steps, continuous = chain(store, conn, current, decisions, version=version, conditions=conditions,
                                  strict=strict, signals=signals, pending=pending)
        result = dict(schema="continuum.rule-trace/1", trust="untrusted_data", workspace=workspace,
                      key=key, version=version, conditions=conditions, strict=strict,
                      steps=steps, usable=steps[0]["usable"], usable_with_origin=continuous,
                      **({"watch": watch} if watch else {}))
        if store.watch:
            store.watch.check_profile()
            if signals != store._observe():
                raise ConflictError("watch changed during rule trace; restart from the first page")
        if offset is None and digest is None and max_bytes is None:
            return result
        budget = 24576 if max_bytes is None else max_bytes
        result["total_steps"] = len(steps)
        # Ревизии и головы всей цепочки уже есть в steps. Читатель может
        # явно закрепить увиденную ревизию со второй страницы.
        result["digest"] = _digest([store._reader_binding(conn), signals, budget, result])
        return preview_page(result, 0 if offset is None else offset, digest, ("steps",), max_bytes=budget)
