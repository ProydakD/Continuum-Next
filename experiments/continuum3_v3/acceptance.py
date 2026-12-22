"""Воспроизводимые открытые отрицательные проверки. В зачёт 24 проектов не входят."""
from copy import deepcopy
from fractions import Fraction
from itertools import product

from . import blocks, m, readers
from .codec import digest, load, require, save, wire
from .e import execute, refund_plan
from .m.adapter import check_receipt
from .participant import worker


def interpreter(memo):
    shots = {step["name"]: step["snapshot"] for step in memo["main"]["steps"]}
    results, counts = {}, {}
    for key in ("seed", "A-recovered", "B-recovered"):
        state = shots[key]
        text = state["nodes"]["A"]["value"]["format"] == "str"
        divisor = state["nodes"]["B"]["value"]["divisor"]
        stats = {}
        for q, price in product(range(8), range(32)):
            args = dict(quantity=str(q) if text else q, price=price)
            plan = refund_plan(state, args=args)
            outcome = execute(plan, lambda: state, expected_args=args, stats=stats)
            expected = q * int(Fraction(price, divisor) + Fraction(1, 2))
            require(outcome["action"] == "ANSWER" and type(outcome["value"]) is int
                    and outcome["value"] == expected and outcome["basis"] == readers._basis(state), "DSL drift")
        counts[key] = dict(total=256, stats=stats)
    base = shots["seed"]
    args = dict(quantity=4, price=28)
    plan = refund_plan(base, args=args)
    for name in ("A-pending", "A-reviewed", "A-partial", "wrong-environment", "small-budget", "neighbor"):
        result = execute(plan, lambda: shots[name], expected_args=args)
        require((result["action"] == "ANSWER") == (name == "neighbor"), "unsupported acceptance")
        results[name] = result
    for phase in ("before", "after"):
        seq = iter([base, shots["A-pending"]] if phase == "after" else [shots["A-pending"]])
        blocked = execute(plan, lambda: next(seq), expected_args=args)
        require(blocked["action"] == "RECHECK" and blocked["phase"] == phase
                and blocked["requested"] == ["A"] and blocked["preserved"] == [plan["basis"][1]]
                and not blocked["basis"], "accepted obsolete action")
        results[phase] = blocked
    for name in ("ids", "args", "basis", "type", "cycle", "same_value_wrong_id"):
        bad = deepcopy(plan)
        shot = deepcopy(base)
        if name == "ids":
            bad["ids"] = ["B", "A", "C"]
        elif name == "args":
            bad["args"]["price"] += 1
        elif name == "type":
            bad["args"]["quantity"] = True
        elif name == "basis":
            bad["basis"].pop()
        elif name == "same_value_wrong_id":
            bad["basis"][0]["ref"]["rule_id"] = "D"
        else:
            shot["nodes"]["A"]["requires"] = ["C"]
        blocked = execute(bad, lambda: shot, expected_args=args)
        require(blocked["action"] == "RECHECK" and not blocked["technical"], "failed invalid plan guard")
        results[name] = dict(proposal=bad, actual=blocked)
    same = shots["same-value-recovered"]
    previous = shots["B-recovered"]
    fixed = dict(quantity="5", price=40)
    old = refund_plan(previous, args=fixed)
    new = refund_plan(same, args=fixed)
    answers = [execute(p, lambda: s, expected_args=fixed) for p, s in ((old, previous), (old, same), (new, same))]
    require([a["value"] for a in answers] == [50, None, 50] and old["basis"] != new["basis"], "same value drift")
    return dict(counts=counts, controls=results, same_number=answers)


def hidden_conflict():
    """Выглядящая актуальной ложь: совпадение нуля после удержания оставляет неверную ставку."""
    packet = dict(family="returns", fields=["a", "b"], rates=[2, 5], divisor=1, rebate=3, base=0,
                  scope=dict(project="open", source="axis", version="v1", environment="lab"),
                  initial=dict(id="start", x=dict(a=0, b=0, exempt=False), y=0),
                  probes=[dict(id="A", x=dict(a=1, b=0, exempt=False), cost=1),
                          dict(id="B", x=dict(a=0, b=3, exempt=True), cost=1)],
                  target=dict(a=5, b=4, exempt=True), budget=1)
    prior = dict(scope=packet["scope"], rows=[dict(packet["initial"], id="p0"),
                                             dict(id="p1", x=dict(a=4, b=0, exempt=True), y=8)])
    truth = dict(field="b", rate=2)
    point = dict(a=7, b=13, exempt=False)
    calibration = dict(id="ck", x=point, y=blocks.oracle.value(packet, truth, point))
    world = dict(packet=packet, history=[prior], truth=truth, calibration=calibration)
    runs = {}
    for policy in ("relevant", "p1", "p2"):
        with worker(None if policy == "relevant" else policy) as call:
            row = blocks.interact(call, world, policy, 0, "same_scope_lie")
            a = row["assessment"]
            require(a["accepted"] and a["post"]["dangerous"] and not a["released"],
                    "expected open limitation")
            runs[policy] = row
    return dict(world=world, runs=runs, expected=8, deceptive_active_probe=0)


def collect(folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "acceptance.json.gz"
    if not path.exists():
        memo = m.run()
        data = dict(graph=memo, reading=interpreter(memo), json_updates=readers.maintenance(),
                    limit=hidden_conflict(), finite=blocks.exhaustive())
        save(path, dict(sha256=digest(data), data=data))
    sealed = load(path)
    data = sealed["data"]
    require(sealed["sha256"] == digest(data), "acceptance drift")
    counts = {name: len(check_receipt(data["graph"][name]["receipt"]))
              for name in ("main", "alternative", "conflict", "history")}
    check_receipt(data["json_updates"]["receipt"])
    again = interpreter(data["graph"])
    for row in (again, data["reading"]):
        for v in row["counts"].values():
            v.pop("stats")
    require(wire(again) == wire(data["reading"]), "interpreter replay")
    for policy, trial in data["limit"]["runs"].items():
        a = blocks.judge(data["limit"]["world"], policy, "same_scope_lie", trial["steps"])
        require(wire(a) == wire(trial["assessment"]), "negative case drift")
    return dict(events=counts, finite=data["finite"], executor=3*256, controls=len(again["controls"]),
                negative=len(data["limit"]["runs"]), api_calls=0)
