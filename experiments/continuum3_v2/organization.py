"""Контролируемый перенос частной истории; без смены модели или специализации."""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from . import cycle, metrics, public, score
from .journal import Journal, check_receipt
from .protocol import digest, encode, generate, load, require, save, schedule, versions, view

ARMS = ("continuous", "reset", "reset_private")


class Writer(public.Mechanism):
    """После опровергнутого прогноза меняет позицию следующей пробы. Не знает мира."""
    def __init__(self, private=None):
        super().__init__()
        self.private = private

    def choose(self, lab, history, rules):
        probe = lab["probes"][int(bool(self.private and self.private["refuted"]))]
        hypothesis = public.candidates(lab, lab["initial"])[0]
        self.plan = dict(probe_id=probe["id"], formula=hypothesis, forecast=public.evaluate(hypothesis, probe["x"]))
        return self.plan

    def publish(self, lab, observations):
        proposal = super().publish(lab, observations)
        self.private = dict(plan=self.plan, refuted=encode(self.plan["forecast"]) != encode(observations[-1]["y"]))
        return proposal


class CopiedForecast(cycle.Investigator):
    """Отрицательный контроль по известному классу ошибки v1, не замена живого автора."""
    def publish(self, lab, observations):
        proposal = super().publish(lab, observations)
        return dict(proposal, forecast=observations[-1]["y"])


def experiment(root, spec):
    world = generate(spec)
    db = Journal(root / "start.sqlite3")
    first = Writer()
    one = cycle.acquire(world, world["labs"][0], db, cycle.local(first), [], [])
    history, rules = db.read(world["labs"])
    require(history == one["rows"] and rules == ([one["rule"]] if one["rule"] else []), "first readback")
    initial = db.receipt()
    private = deepcopy(first.private)
    branches = {}
    for arm, actor in zip(ARMS, (first, Writer(), Writer(deepcopy(private))), strict=True):
        started = perf_counter_ns()
        fork = db.fork(arm)
        prior = fork.read(world["labs"])
        require(prior == (history, rules), "fork input")
        second = cycle.acquire(world, world["labs"][1], fork, cycle.local(actor), *prior)
        final, published = fork.read(world["labs"])
        require(final == history + second["rows"] and published == rules +
                ([second["rule"]] if second["rule"] else []), "second readback")
        packet = view("C", world["questions"]["base"], final, published)
        result = cycle.reading(world, packet, cycle.local(public.Mechanism()))
        branches[arm] = dict(second=second, receipt=fork.receipt(initial["events"]), packet=packet, reading=result,
                             private_bytes=len(encode(private).encode()) if arm == "reset_private" else 0,
                             shared_bytes=len(encode(prior).encode()), elapsed_ns=perf_counter_ns() - started)
    return dict(first=one, receipt=initial, private=private, branches=branches)


def forecast_control(root, spec):
    """Пары с одинаковыми заранее выбранными пробами, не два независимых мира."""
    world = generate(spec)
    result = {}
    for label, actor, calculated in (("normal", cycle.Investigator, False), ("normal_calc", cycle.Investigator, True),
                                    ("copy", CopiedForecast, False), ("copy_calc", CopiedForecast, True)):
        folder = root / label
        folder.mkdir()
        db, snapshots, attempts = cycle.training(folder, world, lambda: cycle.local(actor()), calculated=calculated)
        packet = view("C", world["questions"]["base"], **snapshots[-1])
        result[label] = dict(attempts=attempts, packet=packet, receipt=db.receipt(),
                             reading=cycle.reading(world, packet, cycle.local(public.Mechanism())))
    return result


def _check_attempt(attempt, lab, events):
    rows = attempt["rows"]
    proposal = attempt["publish"]["answer"]
    body = [e["payload"] for e in events if e["task_id"] == attempt["task"]]
    require(body[2]["result"] == encode(attempt["commit"]) and body[3]["result"] == encode(attempt["forecast"])
            and body[-1]["result"] == attempt["outcome"], "commit/order drift")
    prediction = cycle._forecast(proposal, lab["calibration"])
    require(prediction == attempt["forecast"]["computed"] and proposal == attempt["forecast"]["proposal"]
            and attempt["status"] == score.check_plan(lab, attempt["commit"]["plan"]), "hypothesis drift")
    if attempt["calculated"]:
        proposal = dict(proposal, forecast=prediction)
    result = score.verify(lab, rows[-2], rows[-1], proposal)
    require(result["accepted"] == (attempt["rule"] is not None), "admission drift")


def _check_answer(world, item):
    p, r = item["packet"], item["reading"]
    require(p["question"] == world["questions"]["base"] and digest(p) == r["packet"]
            and r["score"] == score.assess(world, p["question"], p["history"], r["response"]["answer"]),
            "readback drift")


def validate(spec, row):
    world = generate(spec)
    base = check_receipt(row["receipt"])
    _check_attempt(row["first"], world["labs"][0], base)
    for branch in row["branches"].values():
        events = check_receipt(branch["receipt"], base)
        _check_attempt(branch["second"], world["labs"][1], events)
        _check_answer(world, branch)
    a, b = [row["branches"][k] for k in ("continuous", "reset_private")]
    require(a["packet"] == b["packet"] and a["second"]["commit"] == b["second"]["commit"], "private replay")
    for case in row["control"].values():
        events = check_receipt(case["receipt"])
        for attempt, lab in zip(case["attempts"], world["labs"], strict=True):
            _check_attempt(attempt, lab, events)
        _check_answer(world, case)
        require(case["packet"]["history"] == row["control"]["normal"]["packet"]["history"], "unequal trials")


def summary(rows):
    results = {}
    for arm in ARMS:
        sample = [r["branches"][arm] for r in rows]
        results[arm] = dict(pairs=sum(len(b["packet"]["rules"]) == 2 for b in sample),
                            goals=sum(b["reading"]["score"]["goal_ok"] for b in sample),
                            shared_bytes=sum(b["shared_bytes"] for b in sample),
                            extra_bytes=sum(b["private_bytes"] for b in sample),
                            branch_ns=sum(b["elapsed_ns"] for b in sample),
                            probes=2 * len(rows), calibrations=2 * len(rows))
    changes = sum(r["branches"]["continuous"]["second"]["commit"] != r["branches"]["reset"]["second"]["commit"]
                  for r in rows)
    goals = [[r["branches"][k]["reading"]["score"]["goal_ok"] for r in rows] for k in ARMS]
    controls = {}
    for k in rows[0]["control"]:
        cases = [r["control"][k] for r in rows]
        controls[k] = dict(accepted=sum(len(c["packet"]["rules"]) for c in cases),
                           pairs=sum(len(c["packet"]["rules"]) == 2 for c in cases),
                           goal=sum(c["reading"]["score"]["goal_ok"] for c in cases))
    return dict(worlds=len(rows), branches=results, changed_plans=changes,
                continuous_minus_reset=metrics.paired(goals[0], goals[1]),
                private_minus_reset=metrics.paired(goals[2], goals[1]), control=controls, api_calls=0)


def execute(folder, command, salt=None):
    if command == "run":
        require(salt, "organization salt required")
        folder.mkdir(parents=True, exist_ok=False)
        save(folder / "plan.json", dict(**versions("organization", "metrics"), salt=salt,
                                         worlds=schedule("organization", salt, 12)))
    plan = load(folder / "plan.json")
    require(plan == dict(**versions("organization", "metrics"), salt=plan["salt"],
                         worlds=schedule("organization", plan["salt"], 12)), "plan drift")
    rows = []
    for i, spec in enumerate(plan["worlds"]):
        path = folder / f"w{i:02}.json.gz"
        if not path.exists():
            require(command != "audit", "incomplete study")
            with TemporaryDirectory() as work:
                row = experiment(Path(work), spec)
                row["control"] = forecast_control(Path(work), spec)
                validate(spec, row)
                save(path, row)
        row = load(path)
        validate(spec, row)
        rows.append(row)
    result = dict(plan=digest(plan), data=digest(rows), **summary(rows))
    path = folder / "result.json"
    if path.exists() or command == "audit":
        require(load(path) == result, "results drift")
    else:
        save(path, result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "resume", "audit"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--salt")
    print(encode(execute(**vars(parser.parse_args()))))
