import json
from importlib import import_module

stage_api = import_module("experiments.tide.021.run")
stage, act, live = stage_api.stage, stage_api.act, stage_api.live


def switch(case, predict):
    duration, delay, extension = case
    with stage() as (a, b, clock):
        key = a.create_task("Timing", "handover", "wait")["id"]
        act(a, key, "take", 1, duration)
        clock.return_value += delay
        act(a, key, "renew", 2, extension)
        until = live(b, key)["lease_until"]
        clock.return_value = predict(case, until)
        try:
            act(b, key, "take", 3)
        except stage_api.ConflictError:
            return False, False
        return True, clock.return_value == until


def first(case):
    lo, hi = 100 + case[1], 500
    while lo < hi:
        trial = (lo + hi) // 2
        if switch(case, lambda *_: trial)[0]:
            hi = trial
        else:
            lo = trial + 1
    return lo


def candidates(case):
    length, delay, extra = case
    return [100 + length, 100 + delay + extra, 100 + length + extra]


if __name__ == "__main__":
    lessons = [(90, 10, 30), (60, 40, 90)]
    observed = [first(case) for case in lessons]
    fits = [aggregate for aggregate in (min, max)
            if [aggregate(candidates(case)[:2]) for case in lessons] == observed]
    exam = [(300, 10, 80), (60, 58, 30), (70, 40, 30), (130, 50, 50)]
    policies = {"last": lambda c, u: candidates(c)[1], "field": lambda c, u: u}
    for fit in fits:
        policies[fit.__name__] = lambda c, u, f=fit: f(candidates(c)[:2])
    print(json.dumps({"first": observed, "exact": {
        name: sum(switch(case, fn)[1] for case in exam) for name, fn in policies.items()}}))
