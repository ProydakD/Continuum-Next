"""Одна траектория: автор → реальные замеры → публикация → новый читатель."""
from __future__ import annotations

from copy import deepcopy
from time import perf_counter_ns

from . import public, score, worlds
from .journal import Journal
from .protocol import digest, encode, parse_note, require, verify_pair, view


class Investigator(public.Mechanism):
    """Фиксированный программный автор для измерения передачи, не участник отбора."""
    def choose(self, lab, history, rules):
        hypotheses = public.candidates(lab, lab["initial"])
        probe, = [p for p in lab["probes"] if len({public.evaluate(h, p["x"]) for h in hypotheses}) > 1]
        return dict(probe_id=probe["id"], formula=hypotheses[0],
                    forecast=public.evaluate(hypotheses[0], probe["x"]))


def local(actor):
    def call(method, **args):
        start = perf_counter_ns()
        answer = getattr(actor, method)(**deepcopy(args))
        return dict(answer=answer, ns=perf_counter_ns() - start)
    return call


def _forecast(entry, x):
    if not isinstance(entry, dict):
        return None
    try:
        return public.evaluate(entry["formula"], x)
    except (ValueError, KeyError, TypeError):
        return None


def acquire(world, lab, journal, call, history, rules, *, calculated=False):
    """Ни план, ни предложение нельзя адаптировать к соответствующему измерению."""
    plan_call = call("choose", lab=lab, history=history, rules=rules)
    plan = plan_call["answer"]
    status = score.check_plan(lab, plan)
    before = dict(scope=public.binding(lab), cost=dict(probe=1, calibration=1), plan=plan)
    if status["allowed"]:
        probe, = [p for p in lab["probes"] if p["id"] == plan["probe_id"]]
        before["computed"] = _forecast(plan, probe["x"])
    task = journal.begin(lab, before)
    attempt = dict(commit=before, choose=plan_call, status=status, task=task, rule=None,
                   rows=list(lab["initial"]), calculated=calculated)
    if (not status["allowed"] or not status["consistent"]
            or set(plan) != {"probe_id", "formula", "forecast"}):
        attempt.update(outcome="invalid_plan", skipped=["probe", "publish", "calibration"])
        journal.finish(task, None, None, attempt["outcome"])
        return attempt

    obs = worlds.measure(world, lab, plan["probe_id"])
    attempt["rows"].append(obs)
    forecast = before["computed"] if calculated else plan["forecast"]
    attempt["refuted"] = encode(forecast) != encode(obs["y"])
    publication = call("publish", lab=lab, observations=attempt["rows"])
    proposal = publication["answer"]
    predicted = _forecast(proposal, lab["calibration"])
    committed = dict(proposal=proposal, computed=predicted, measurement_id=obs["id"])
    journal.predict(task, obs, committed)
    calibration = worlds.measure(world, lab)
    attempt["rows"].append(calibration)
    submitted = score.verify(lab, obs, calibration, proposal)
    alternative = score.verify(lab, obs, calibration, dict(proposal, forecast=predicted)
                               if isinstance(proposal, dict) else {})
    admitted = alternative if calculated else submitted
    if not isinstance(proposal, dict) or set(proposal) != {*public.binding(lab), "formula", "basis", "forecast"}:
        outcome = "invalid_publication"
    elif admitted["accepted"]:
        rule = dict(**public.binding(lab), formula=proposal["formula"], basis=[r["id"] for r in attempt["rows"]])
        attempt["rule"] = rule
        outcome = "verified"
    else:
        outcome = "inconclusive" if not admitted["distinguishing"] else "failed_check"
    attempt.update(publish=publication, forecast=committed, submitted=submitted,
                   recomputed=alternative, outcome=outcome, skipped=[])
    journal.finish(task, calibration, attempt["rule"], outcome)
    return attempt


def _confirm(journal, inputs, observations, rules):
    history, visible = journal.read(inputs)
    require(encode([history, visible]) == encode([observations, rules]), "journal readback mismatch")
    return dict(history=history, rules=visible)


def training(root, world, new_author, *, calculated=False):
    journal = Journal(root / "study.sqlite3")
    journal.neighbor(world["neighbor"])
    snapshots = [dict(history=[], rules=[])]
    attempts = []
    for lab in world["labs"]:
        past = snapshots[-1]
        attempt = acquire(world, lab, journal, new_author(), **past, calculated=calculated)
        attempts.append(attempt)
        rules = past["rules"] + ([attempt["rule"]] if attempt["rule"] else [])
        snapshots.append(_confirm(journal, world["labs"], past["history"] + attempt["rows"], rules))
    return journal, snapshots, attempts


def trajectory(root, world, new_author, *, calculated=False):
    start = perf_counter_ns()
    db, snapshots, attempts = training(root, world, new_author, calculated=calculated)
    frozen = snapshots[-1]
    history, rules = frozen["history"], frozen["rules"]
    receipts = {"base": db.receipt()}
    prefix = receipts["base"]["events"]
    identical = db.fork("identical")
    _confirm(identical, world["labs"], history, rules)
    receipts["identical"] = identical.receipt(prefix)
    neighbor = db.fork("neighbor")
    side_change = neighbor.change("before", world["neighbor"])
    side = _confirm(neighbor, world["labs"], history, rules)
    receipts["neighbor"] = neighbor.receipt(prefix)

    index = world["changed_index"]
    replacement, old = world["replacement"], world["labs"][index]
    require(old["source"] == replacement["source"] and old["version"] != replacement["version"],
            "invalid change")
    branch = db.fork("changed")
    update = branch.change(old["version"], replacement)
    inputs = world["questions"]["changed"]["inputs"]
    remaining = [r for r in rules if public.binding(r) != public.binding(old)]
    changed = _confirm(branch, inputs, history, remaining)
    receipts["changed"] = branch.receipt(prefix)

    recovery = acquire(world, replacement, branch, new_author(), **changed, calculated=calculated)
    current = [*remaining, *([recovery["rule"]] if recovery["rule"] else [])]
    recovered = _confirm(branch, inputs, history + recovery["rows"],
                         [r for entry in inputs for r in current if public.binding(entry) == public.binding(r)])
    receipts["recovery"] = branch.receipt(prefix + receipts["changed"]["events"])
    require(db.receipt() == receipts["base"], "base was modified")
    return dict(episodes=attempts, snapshots=snapshots, frozen=digest(frozen), receipts=receipts,
                neighbor_change=side_change, change=update, neighbor=side, changed=changed,
                recovery=recovery, recovered=recovered, cycle_ns=perf_counter_ns() - start)


def packets(world, trace, *, complete):
    initial, one, two = trace["snapshots"]
    q = world["questions"]
    views = {k: view(k, q["base"], **two) for k in "ABCDE"}
    verify_pair(views["C"], views["E"], complete=complete)
    require(all(encode(views[k]["history"]) == encode(two["history"]) for k in "BCDE"),
            "unequal primary inputs")
    require(parse_note(views["D"]["memo"]) == two["rules"], "lossy memo")
    views.update(zero=view("C", q["base"], **initial), one=view("C", q["base"], **one),
                 transfer=view("C", q["transfer"], **two), identical=view("C", q["base"], **two),
                 changed=view("C", q["changed"], **trace["changed"]),
                 neighbor=view("C", q["neighbor"], **trace["neighbor"]),
                 recovery=view("C", q["changed"], **trace["recovered"]))
    return views


def reading(world, packet, call, budget=None):
    question, history = packet["question"], packet["history"]
    start = perf_counter_ns()
    rules = parse_note(packet["memo"]) if packet["memo"] else packet["rules"]
    parsing = perf_counter_ns() - start if packet["memo"] else 0
    response = call("read", question=question, history=history, rules=rules, budget=budget)
    answer = response["answer"]
    assessment = score.assess(world, question, history, answer)
    return dict(packet=digest(packet), bytes=len(encode(packet).encode()), budget=budget,
                response=response, parse_ns=parsing, score=assessment)
