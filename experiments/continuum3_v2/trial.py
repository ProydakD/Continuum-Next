"""Парные программные чтения с одинаковой публикацией и на собственных траекториях."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from . import cycle, score
from .executor import Participant
from .journal import check_receipt
from .protocol import digest, encode, generate, note, require, verify_pair


def reference(spec):
    world = generate(spec)
    with TemporaryDirectory() as work:
        result = cycle.trajectory(Path(work), world, lambda: cycle.local(cycle.Investigator()))
    require(len(result["recovered"]["rules"]) == 2, "reference recovery failed")
    cycle.packets(world, result, complete=True)
    return result


def _panel(world, spec, trace, actor, complete):
    packets = cycle.packets(world, trace, complete=complete)
    start = perf_counter_ns()
    text = note(trace["snapshots"][-1]["rules"])
    elapsed = perf_counter_ns() - start
    require(text == packets["D"]["memo"], "memo mismatch")
    order = [*spec["order"], "zero", "one", "transfer", "identical", "neighbor", "changed", "recovery"]
    rows = {k: cycle.reading(world, packets[k], actor.session()) for k in order}
    limited = {}
    for budget in (1, 0):
        limited[str(budget)] = {k: cycle.reading(world, packets[k], actor.session(), budget)
                                for k in spec["order"]}
    return dict(order=order, readings=rows, limited=limited,
                memo=dict(ns=elapsed, bytes=len(text.encode())), packets=digest(packets))


def run(spec, shared, plugin=None, enabled=True):
    started = perf_counter_ns()
    world = generate(spec)
    with TemporaryDirectory() as root, Participant(plugin, enabled) as actor:
        fixed = _panel(world, spec, shared, actor, True)
        trace = cycle.trajectory(Path(root), world, actor.session)
        own = _panel(world, spec, trace, actor, False)
    result = dict(fixed=fixed, own=own, trajectory=trace, wall_ns=perf_counter_ns() - started)
    audit_result(world, spec, result, shared)
    return result


def audit_trace(world, trace):
    receipts = trace["receipts"]
    base = check_receipt(receipts["base"])
    require(not receipts["identical"]["events"], "identical branch mutated")
    check_receipt(receipts["identical"], base)
    check_receipt(receipts["neighbor"], base)
    changed = check_receipt(receipts["changed"], base)
    events = check_receipt(receipts["recovery"], changed)
    require(trace["frozen"] == digest(trace["snapshots"][-1]), "snapshot drift")
    require(trace["neighbor"] == trace["snapshots"][-1], "neighbor lost knowledge")
    index = world["changed_index"]
    require(trace["change"]["source"] == world["labs"][index]["source"]
            and trace["neighbor_change"]["source"] == world["neighbor"]["source"], "change target drift")
    state = dict(history=[], rules=[])
    require(trace["snapshots"][0] == state, "non-empty initial memory")
    for pos, (attempt, lab) in enumerate(zip([*trace["episodes"], trace["recovery"]],
                                              [*world["labs"], world["replacement"]], strict=True)):
        if pos == 2:
            state = dict(history=state["history"], rules=[r for r in state["rules"] if r["source"] != lab["source"]])
            require(trace["changed"] == state, "wrong retained rule")
        plan = attempt["choose"]["answer"]
        status = score.check_plan(lab, plan)
        require(attempt["status"] == status and attempt["commit"]["plan"] == plan
                and attempt["commit"]["scope"] == cycle.public.binding(lab), "plan drift")
        rows = list(lab["initial"])
        rule = None
        if status["allowed"] and status["consistent"] and set(plan) == {"probe_id", "formula", "forecast"}:
            obs = cycle.worlds.measure(world, lab, plan["probe_id"])
            calibration = cycle.worlds.measure(world, lab)
            rows.extend([obs, calibration])
            proposal = attempt["publish"]["answer"]
            calculated = cycle._forecast(proposal, lab["calibration"])
            original = score.verify(lab, obs, calibration, proposal)
            other = score.verify(lab, obs, calibration, dict(proposal, forecast=calculated)
                                 if isinstance(proposal, dict) else {})
            require(encode(attempt["submitted"]) == encode(original)
                    and encode(attempt["recomputed"]) == encode(other)
                    and attempt["forecast"] == dict(proposal=proposal, computed=calculated, measurement_id=obs["id"]),
                    "forecast drift")
            admission = other if attempt["calculated"] else original
            if (admission["accepted"] and isinstance(proposal, dict)
                    and set(proposal) == {*cycle.public.binding(lab), "formula", "basis", "forecast"}):
                rule = dict(**cycle.public.binding(lab), formula=proposal["formula"], basis=[r["id"] for r in rows])
            outcome = ("invalid_publication" if not isinstance(proposal, dict)
                       or set(proposal) != {*cycle.public.binding(lab), "formula", "basis", "forecast"}
                       else "verified" if rule else "inconclusive" if not admission["distinguishing"] else "failed_check")
        else:
            outcome = "invalid_plan"
        require(attempt["outcome"] == outcome and encode(attempt["rows"]) == encode(rows)
                and encode(attempt["rule"]) == encode(rule), "admission drift")
        journal = [e["payload"] for e in events if e["task_id"] == attempt["task"]
                   and e["action"] != "source_reviewed"]
        require(journal[2]["result"] == encode(attempt["commit"]) and journal[-1]["result"] == outcome
                and (len(rows) == 2 or journal[3]["result"] == encode(attempt["forecast"])), "commit missing")
        readings = [r["text"] for event in journal for r in event.get("entries", [])
                    if r["kind"] == "evidence" and r["id"] != "proof"]
        require(readings == [encode(r) for r in rows], "journal measurement mismatch")
        if rule is not None:
            require(any(e["action"] == "rule_published" and e["payload"]["rule"]["text"] == encode(rule)
                        and e["payload"]["rule"]["origin"]["task_id"] == attempt["task"] for e in events),
                    "rule not published")
        new_rules = state["rules"] + ([rule] if rule else [])
        state = dict(history=state["history"] + rows,
                     rules=[r for i in world["labs"] for r in new_rules if i["source"] == r["source"]])
        saved = trace["snapshots"][pos + 1] if pos < 2 else trace["recovered"]
        require(encode(saved) == encode(state), "snapshot projection mismatch")


def audit_result(world, spec, result, shared):
    audit_trace(world, result["trajectory"])
    for kind, trace in (("fixed", shared), ("own", result["trajectory"])):
        panel = result[kind]
        packets = cycle.packets(world, trace, complete=kind == "fixed")
        require(set(panel["readings"]) == set(packets) and panel["packets"] == digest(packets)
                and panel["order"][:5] == spec["order"] and set(panel["limited"]) == {"0", "1"},
                "missing or changed packet")
        for budget, rows in [(None, panel["readings"]), *panel["limited"].items()]:
            if budget is not None:
                require(set(rows) == set("ABCDE"), "incomplete budget comparison")
            for arm, row in rows.items():
                packet = packets[arm]
                require(row["packet"] == digest(packet) and row["bytes"] == len(encode(packet).encode())
                        and row["budget"] == (None if budget is None else int(budget)), "input drift")
                expected = score.assess(world, packet["question"], packet["history"], row["response"]["answer"])
                require(encode(expected) == encode(row["score"]), "score drift")
        verify_pair(packets["C"], packets["E"], complete=kind == "fixed")


def signature(result):
    """Только результаты и данные, без времён, случайных UUID и программы подсчёта."""
    trace = result["trajectory"]
    answers = {}
    for kind in ("fixed", "own"):
        panel = result[kind]
        answers[kind] = {limit: {k: r["response"]["answer"] for k, r in rows.items()}
                         for limit, rows in [("all", panel["readings"]), *panel["limited"].items()]}
    attempts = [{k: attempt.get(k) for k in ("commit", "forecast", "rows", "outcome", "rule")}
                for attempt in [*trace["episodes"], trace["recovery"]]]
    return digest([attempts, answers])
