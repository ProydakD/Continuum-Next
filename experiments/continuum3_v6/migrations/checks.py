"""Учебные проверки отказов и неразличимости, вне первичных панелей."""

import json

from ..oracle.migrations import judge
from .instrument import paid_trial
from .policy import Policy, first_channel


def example_links():
    return [dict(id=str(k), source="fixture", condition="usd", version="v1", field="fee",
                 env="test", contract="shared", depends=[], old=0) for k in range(8)]


def step_for(i, allowed=True):
    return dict(link=str(i % 8), object=f"o{i}", costs=[1, 1], allowed=allowed)


def example(arm, counts, signal="none"):
    policy = Policy(arm, example_links(), signal)
    events = []
    for i in range(len(counts) * 8):
        step = step_for(i)
        action = policy.choose(step)
        route = int(i % 8 < counts[i // 8])
        answer, grade = paid_trial(step, action["first"], route)
        policy.observe(step, answer["decision"])
        events.append(dict(step=step, action=action, result=answer, **grade))
    return events


def open_controls(kit):
    expected = json.loads((kit / "evidence/open-i-iii.json").read_bytes())["III"]
    controls = {}
    prefixes = []
    for key, changed in (("mass_with_two_exceptions", 6), ("local_only", 2)):
        traces, costs = {}, {}
        for arm in ("LAST", "SWITCH2"):
            events = example(arm, [changed] * 2)
            costs[arm] = sum(e["cost"] for e in events)
            traces[arm] = [dict(step=i, first=e["action"]["first"], key=int(e["step"]["link"]),
                                probes=[r["channel"] for r in e["result"]["probes"]], paid=e["paid"])
                           for i, e in enumerate(events)]
            if sum(e["paid"] for e in events[8:]) != 8:
                raise ValueError("unnecessary second-pass probe")
        references = expected["controls"][key]
        if costs != references["cost"] or traces != references["traces"]:
            raise ValueError("open example mismatch")
        prefixes.append(example("MIGRATE", [changed])[:3])
        controls[key] = dict(cost=costs, traces=traces)
    if prefixes[0][:2] != prefixes[1][:2] or prefixes[0][2]["action"] != prefixes[1][2]["action"]:
        raise ValueError("unequal behavior on identical observations")
    if prefixes[0][2]["result"]["decision"] == prefixes[1][2]["result"]["decision"]:
        raise ValueError("degenerate control")
    return dict(controls=controls, migrate_prefix=prefixes)


def withdrawal():
    policy = Policy("MIGRATE", example_links(), "global")
    for i in range(4):
        policy.observe(step_for(i), 1)
    key = "4"
    stale = step_for(4)
    a, _ = paid_trial(stale, policy.choose(stale)["first"], 0)
    policy.observe(stale, a["decision"])
    local = policy.choose(step_for(12))
    policy.revoke(key)
    blocked = step_for(12, allowed=False)
    stopped, veto = paid_trial(blocked, policy.choose(blocked)["first"], 0)
    policy.observe(stale, a["decision"])  # повтор квитанции того же объекта
    step = step_for(20)
    forecast = policy.choose(step)
    rejected = judge(step, 0, a)
    absent, penalty = paid_trial(step, forecast["first"], 1, unavailable=True)
    policy.observe(step, absent["decision"])
    if policy.choose(step) != forecast:
        raise ValueError("timeout became evidence")
    current = step_for(28)
    fresh, grade = paid_trial(current, policy.choose(current)["first"], 1)
    policy.observe(current, fresh["decision"])
    if (local["first"] != 0 or forecast["n"] != 4 or forecast["first"] != 1
            or veto["cost"] is not None or not veto["success"] or stopped["probes"]
            or rejected["covered"] or "outside_scope" not in rejected["violations"]
            or penalty["covered"] or penalty["cost"] != 2 or not grade["covered"]):
        raise ValueError("revocation/recovery failed")
    return dict(exception=a, before=local, blocked=veto, replay=rejected, recovered_mass=forecast,
                timeout=[absent, penalty], fresh=[fresh, grade], after=policy.choose(step_for(36)))


def controls(kit):
    step = dict(step_for(0), costs=[1, 2])
    skipped = judge(step, 0, None)
    refused = judge(step, 0, dict(probes=[], decision=None))
    blocked = judge(dict(step, allowed=False), 0, dict(probes=[], decision=None))
    if (skipped["cost"], refused["cost"], blocked["paid"], blocked["cost"]) != (3, 3, 0, None):
        raise ValueError("wrong penalty")
    return dict(open=open_controls(kit), omitted=skipped, refusal=refused, forbidden=blocked,
                withdrawal=withdrawal(), price=[first_channel(.7, x) for x in ([1, 1], [5, 1])],
                stress={name: example("MIGRATE", counts, signal) for name, counts, signal in [
                    ("zero", [0, 0], "none"), ("full", [8, 8], "global"),
                    ("waves", [2, 4, 6, 8], "partial"), ("rollback", [8, 8, 0, 0], "global"),
                    ("false_alarm", [0, 0], "global")]})
