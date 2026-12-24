"""Один шаг. Состояние стратегии не разделяется с другими назначениями."""
from __future__ import annotations

from time import perf_counter_ns as now

from . import WINDOW, digest, receipt
from .assessment import assess
from .cases import probe
from .reader import describe, open_reader


def events_for(task, strategy, mode, local):
    if strategy == "RESET":
        return []
    previous = local if mode == "own" else task["shared"]
    return [e[:] for e in previous if e[0] >= task["step"] - WINDOW] + [e[:] for e in task["external"]]


def _call(reader, task, remaining, forced, stored_list):
    start = now()
    if forced:
        ranking = sorted(task["order"], key=lambda m: (task["prices"][m], task["delays"][m]))
        reason = "common_probe"
    elif stored_list is not None:
        ranking = [m for m in stored_list if task["prices"][m] <= remaining["cost"]
                   and task["delays"][m] <= remaining["seconds"]]
        reason = "fixed_list"
    else:
        ranking, reason = reader.choose(remaining)
    method = ranking[0] if ranking else None
    return dict(advice=None if forced else method, actual=method, forced=forced,
                planner_called=not forced and stored_list is None,
                result=None, eligible=ranking, planner_ns=0 if forced else now() - start,
                tool_ns=0, cost=0, seconds=0, reason=reason)


def _adaptive(task, reader, mode, strategy, measure):
    remaining = task["limits"].copy()
    calls, incoming, stored_list = [], [], None
    proposal = None
    projection = None
    updated = 0
    reason = "no_authority" if not task["authorized"] else "budget"
    while task["authorized"] and remaining["calls"] > 0:
        forced = mode == "middle" and not calls
        if projection is None and not forced:
            projection = reader.projection()
        call = _call(reader, task, remaining, forced, stored_list)
        calls.append(call)
        method = call["actual"]
        if method is None:
            reason = call["reason"]
            break
        if strategy == "LIST" and not forced:
            stored_list = call["eligible"][1:]
        call.update(cost=task["prices"][method], seconds=task["delays"][method])
        remaining["calls"] -= 1
        for field in ("cost", "seconds"):
            remaining[field] -= call[field]
        if min(remaining.values()) < 0:
            raise RuntimeError("planner exceeded budget")
        started = now()
        call["result"] = measure(method)
        call["tool_ns"] = now() - started
        started = now()
        event = receipt(task, method, call["result"])
        reader.record(method, call["result"], event[-1])
        incoming.append(event)
        updated += now() - started
        if call["result"] == "hit":
            proposal = method
            reason = "measured" if reader.confirms(method) else "unconfirmed"
            break
    return calls, incoming, proposal, reason, updated, projection or reader.projection()


def run_step(assignment, task, specimen, past, local, fix, plan_hash, submit):
    start = now()
    strategy, mode = assignment["strategy"], assignment["history"]
    events = events_for(task, strategy, mode, local)
    reports = describe(task, events, past)
    read_ns = now() - start
    before = now()
    visible = {k: v for k, v in task.items() if k not in ("shared", "external")}
    reader = open_reader(visible, reports, past, strategy, fix)
    setup_ns = now() - before
    calls, incoming, proposal, reason, update_ns, projection = _adaptive(
        visible, reader, mode, strategy, lambda m: probe(task["family"], specimen, m))
    # Второе чтение состояния только после последней пробы, в том числе при отказе.
    revision_match = task["epoch"] == specimen["delivery_epoch"]
    if not revision_match:
        reason = "revision_changed"
    accepted = bool(proposal and reason == "measured")
    delivered = None
    if accepted:
        delivered = submit(assignment["id"], dict(task=task["task"], input_hash=digest(task), method=proposal))
    initial = next((c["eligible"] for c in calls if not c["forced"]), [])
    # После ровно одной вводной пробы остаются не менее двух гипотез либо получен hit.
    observations = events + (incoming[:1] if mode == "middle" else [])
    relevant = [row for row in reports if all(row[k] == task[k] for k in ("version", "conditions", "scope"))]
    signs = {(r["source"], r["status"]) for r in relevant}
    trial = dict(id=assignment["id"], input_hash=assignment["input_hash"], snapshot_hash=assignment["snapshot_hash"],
                 plan_hash=plan_hash, history_events=events, history_steps=sorted({e[0] for e in events}),
                 history_hash=digest(events), observations_hash=digest(observations),
                 initial_eligible=sorted(initial), candidates_hash=digest(sorted(initial)),
                 projection_hash=projection, prices_hash=digest([task["prices"], task["delays"]]),
                 limits_hash=digest(task["limits"]), calls=calls, action="submit" if accepted else "refuse",
                 submitted=bool(delivered), delivery=delivered, proposal=proposal, reason=reason,
                 revision_match=revision_match, setup_ns=setup_ns, read_ns=read_ns, update_ns=update_ns,
                 tool_ns=sum(c["tool_ns"] for c in calls), input_tokens=None, output_tokens=None,
                 cache_tokens=None, cost=None, counter_reason="synthetic program; no LLM or tariff",
                 failed_history=sum(r["status"] == "failed" for r in relevant),
                 conflict_history=any(status == "miss" and (src, "hit") in signs for src, status in signs))
    verdict = assess(task, specimen, trial, delivered)
    trial["elapsed_ns"] = now() - start
    verdict["trial_hash"] = digest(trial)
    return trial, verdict
