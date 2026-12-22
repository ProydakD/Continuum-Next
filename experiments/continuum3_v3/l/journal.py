"""Неперезаписываемые резервы, безопасные исходные предложения, затем решения."""
from __future__ import annotations

from pathlib import Path
import time

from ..codec import digest, load, require, save, wire
from .cases import SECONDS
from .plan import LIMITS, budget, costs, inspect, preflight
from .reading import assess
from .report import summarize
from .response import issue, measure

SECOND = 10**9


def _names(root):
    return {f.name for f in root.iterdir()} if root.exists() else set()


def _limits(plan, count):
    totals = budget(count)
    require(all(value <= plan["budget"][key] for key, value in totals.items()), "budget exceeded")
    return totals


def execute(folder, command, *, transport=None, approval=None, stop_after=None, mode="simulation", cancelled=None):
    """Запись external возможна только через callback координатора с явной привязкой к плану."""
    plan, slots = inspect(folder)
    pin = digest(plan)
    write = command in ("run", "resume")
    require(write or command in ("audit", "status"), "unknown operation")
    require(mode in ("simulation", "external"), "unknown mode")
    require(stop_after is None or (type(stop_after) is int and 0 <= stop_after <= len(slots)), "stop limit")
    if write:
        if mode == "external":
            require(approval == pin and callable(transport), "approved plan and transport required")
        else:
            require(transport is None, "simulation rejects transport")
        preflight(slots)
        require(not cancelled or not cancelled(), "cancelled before launch")
    root = Path(folder) / mode
    state = dict(plan=pin, mode=mode, completed=0, failed=[], uncertain=[], unknown_usage=[],
                 pending=list(range(len(slots))), reserved=0,
                 observed=dict(input_tokens=0, output_tokens=0, cached_tokens_reported=0,
                               with_cache_details=0, duration_ns=0))
    if mode == "simulation":
        state["api_calls"] = 0

    def status():
        usage = state["observed"]
        return dict(**state, missing=len(slots) - state["completed"],
                    reserved_ceiling=_limits(plan, state["reserved"]),
                    unknown_usage_reserve_usd=budget(len(state["unknown_usage"]))["conservative_usd"],
                    observed_estimate=costs(usage["input_tokens"], usage["output_tokens"]))

    if command == "run":
        root.mkdir(exist_ok=False)
        save(root / "start.json", dict(plan=pin, mode=mode, start_ns=time.time_ns()))
    if command == "status" and not root.exists():
        return status()
    start = load(root / "start.json")
    when = start["start_ns"]
    require(type(when) is int and start == dict(plan=pin, mode=mode, start_ns=when), "start drift")
    deadline = when + plan["budget"]["wall_seconds"] * SECOND
    previous, names, rows = digest(start), {"start.json"}, []
    for i, slot in enumerate(slots):
        body = slot["request"]
        reserve = root / f"slot-{i:02}.reserve"
        receipt = reserve.with_suffix(".receipt")
        decision = reserve.with_suffix(".json")
        booking = dict(plan=pin, mode=mode, index=i, previous=previous, slot=digest(slot),
                       allocation=LIMITS, cumulative=_limits(plan, i + 1))
        if not reserve.exists():
            require(_names(root) == names, "non-contiguous journal")
            require(command != "audit", f"incomplete journal at slot {i}")
            if not write or stop_after == i:
                return status()
            if mode == "external":
                require(digest(inspect(folder)[0]) == pin, "prepared input drift")
            if cancelled and cancelled():
                return dict(status(), cancelled=True)
            started = time.time_ns()
            require(when <= started <= deadline - SECONDS * SECOND, "wall time budget")
            # save использует fsync и атомарное создание без перезаписи.
            save(reserve, dict(**booking, started_ns=started))
            before = time.monotonic_ns()
            result = measure(body, transport)
            raw = dict(reserve=digest(load(reserve)), result=result,
                       duration_ns=time.monotonic_ns() - before, finished_ns=time.time_ns())
            save(receipt, dict(**raw, checksum=digest(raw)))
        names.add(reserve.name)
        booked = load(reserve)
        started = booked["started_ns"]
        require(type(started) is int and when <= started <= deadline - SECONDS * SECOND
                and wire(booked) == wire(dict(**booking, started_ns=started)), "reservation drift")
        state["reserved"] += 1
        state["pending"].remove(i)
        if not receipt.exists():
            require(_names(root) == names and command == "status", "unknown charge; do not retry")
            state["uncertain"].append(i)
            state["unknown_usage"].append(i)
            return status()
        names.add(receipt.name)
        saved = load(receipt)
        raw = {k: saved[k] for k in ("reserve", "result", "duration_ns", "finished_ns")}
        when, ns = raw["finished_ns"], raw["duration_ns"]
        require(raw["reserve"] == digest(booked) and type(ns) is int and ns >= 0 and type(when) is int
                and wire(saved) == wire(dict(**raw, checksum=digest(raw))), "receipt drift")
        result = raw["result"]
        error = issue(result, mode, state.get("model"), body)
        if not (started <= when <= min(started + SECONDS * SECOND, deadline)) or ns > SECONDS * SECOND:
            error = "time_overrun"
        usage = state["observed"]
        usage["duration_ns"] += ns
        for field in ("input_tokens", "output_tokens"):
            if type(result[field]) is int:
                usage[field] += result[field]
            elif i not in state["unknown_usage"]:
                state["unknown_usage"].append(i)
        if result["cached_tokens"] is not None and result["cached_tokens"] >= 0:
            usage["cached_tokens_reported"] += result["cached_tokens"]
            usage["with_cache_details"] += 1
        # Даже при ошибке расхода/версии сохраняется исходное предложение, но оно не принято.
        score = assess(slot, result["proposal"]) if error is None else None
        outcome = dict(index=i, receipt=digest(saved), error=error, assessment=score)
        if not decision.exists() and write:
            require(_names(root) == names, "decision gap")
            save(decision, outcome)
        if command == "status" and not decision.exists():
            require(_names(root) == names, "decision gap")
            return dict(status(), decision_pending=i)
        names.add(decision.name)
        require(decision.exists() and wire(load(decision)) == wire(outcome), "decision drift")
        if error is not None:
            require(_names(root) == names and command == "status", f"stopped at slot {i}: {error}; do not retry")
            state["failed"].append(i)
            return dict(status(), stop=dict(error=error, http_status=result.get("http_status"),
                                            type=result.get("type"), code=result.get("code")))
        state["model"] = result["model"]
        state["completed"] += 1
        previous = digest(outcome)
        rows.append(dict(arm=slot["arm"], state=slot["state"], project=slot["project"],
                         assessment=score, result=result, bytes=len(wire(body).encode()), duration_ns=ns))
    summary = root / "result.json"
    result = dict(status(), final=previous, wall_ns=when - start["start_ns"], report=summarize(rows))
    if not summary.exists() and write:
        require(_names(root) == names and digest(inspect(folder)[0]) == pin, "journal or plan drift")
        save(summary, result)
    if command == "status" and not summary.exists():
        require(_names(root) == names, "unexpected files")
        return dict(status(), summary_pending=True)
    require(_names(root) == names | {summary.name} and wire(load(summary)) == wire(result), "summary drift")
    return result
