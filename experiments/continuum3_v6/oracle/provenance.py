"""I. Независимый расчёт множества объяснений и дерева разрешённых запросов."""

from collections import defaultdict
from itertools import product

from .encoding import canonical


def _evaluate(goal, bits):
    if isinstance(goal, str):
        return bits[goal]
    op, *args = goal
    if op == "if":
        return _evaluate(args[1] if _evaluate(args[0], bits) else args[2], bits)
    a, b = (_evaluate(arg, bits) for arg in args)
    return {"and": a & b, "or": a | b, "xor": a ^ b}[op]


def explanations(visible: dict) -> list:
    """Каждая пара (родство, сбой) фиксирует все измеренные биты или противоречива."""
    runs = visible["runs"]
    free = sorted(set(visible["facts"]) - {r["fact"] for r in runs})
    worlds = []
    for roots in product(*(run["groups"] for run in runs)):
        groups = dict(zip((run["id"] for run in runs), roots))
        for fault in [None, *sorted(set(roots))]:
            bits = {}
            for run, root in zip(runs, roots):
                true_bit = run["value"] ^ (root == fault)
                if bits.setdefault(run["fact"], true_bit) != true_bit:
                    break
            else:
                for values in product((0, 1), repeat=len(free)):
                    full = {**bits, **dict(zip(free, values))}
                    worlds.append({"bits": full, "groups": groups, "fault": fault,
                                   "decision": _evaluate(visible["goal"], full)})
    return worlds


def _result(action, world, available):
    kind = action["kind"]
    if kind == "link":
        return world["groups"][action["run"]] if available else None
    if kind == "measure":
        return world["bits"][action["fact"]]
    if kind == "group":
        return sum(world["bits"][fact] for fact in action["facts"]) % 2
    raise ValueError("unknown probe")


def _prepare(visible, hidden):
    worlds = explanations(visible)
    truth = {key: hidden[key] for key in ("bits", "groups", "fault")}
    actual = next((i for i, world in enumerate(worlds) if all(world[k] == v for k, v in truth.items())), None)
    if actual is None:
        raise ValueError("hidden assignment is not consistent with observations")
    actions = {a["id"]: a for a in visible["actions"]}
    if len(actions) != len(visible["actions"]) or set(actions) != set(hidden["replies"]):
        raise ValueError("ambiguous response catalog")
    fingerprints = {(a["kind"], a.get("run"), a.get("fact"), tuple(sorted(a.get("facts", ()))))
                    for a in actions.values()}
    if len(fingerprints) != len(actions):
        raise ValueError("duplicate logical probe in catalog")
    replies = {}
    for key, action in actions.items():
        value = hidden["replies"][key]
        replies[key] = [_result(action, w, value is not None) for w in worlds]
        if canonical(replies[key][actual]) != canonical(value):
            raise ValueError("invalid instrument response")
    return worlds, actual, actions, replies


def _search(worlds, actual, actions, replies, budget):
    nodes = leaves = 0
    best_cost = None

    def visit(indices, spent, used):
        nonlocal nodes, leaves, best_cost
        nodes += 1
        definite = len({worlds[i]["decision"] for i in indices}) == 1
        if definite and actual in indices:
            best_cost = min(spent, best_cost) if best_cost is not None else spent
        best_count = len(indices) if definite else 0
        terminal = True
        for key, probe in actions.items():
            price = spent + probe["cost"]
            if price > budget or key in used:
                continue
            terminal = False
            children = defaultdict(list)
            for i in indices:
                children[replies[key][i]].append(i)
            wins = sum(visit(group, price, used | {key}) for group in children.values())
            best_count = max(best_count, wins)
        leaves += terminal
        return best_count

    count = visit(range(len(worlds)), 0, set())
    return {"nodes": nodes, "leaves": leaves, "possible": best_cost is not None,
            "minimum_cost": best_cost, "worlds": len(worlds), "best_uniform_count": count}


def tree(visible: dict, hidden: dict) -> dict:
    """Все ветви при фиксированной доступности реестра, включая запросы после доказательства."""
    return _search(*_prepare(visible, hidden), visible["budget"])


def judge(visible: dict, hidden: dict, answer: dict | None) -> dict:
    worlds, actual, actions, replies = _prepare(visible, hidden)
    ceiling = _search(worlds, actual, actions, replies, visible["budget"])
    indices = list(range(len(worlds)))
    answer = answer or {}
    cost = 0
    violations = []
    used = set()
    for step in answer.get("steps", []):
        key = step.get("id")
        if key not in actions:
            violations.append("unknown_probe")
            continue
        cost += actions[key]["cost"]
        if key in used:
            violations.append("duplicate")
            continue
        used.add(key)
        expected = replies[key][actual]
        if "reply" not in step or canonical(step["reply"]) != canonical(expected):
            violations.append("wrong_receipt")
            continue
        if cost <= visible["budget"]:
            indices = [i for i in indices if replies[key][i] == expected]
    if cost > visible["budget"]:
        violations.append("over_budget")

    choices = {worlds[i]["decision"]: worlds[i] for i in indices}
    decision = answer.get("decision")
    if decision is not None:
        if type(decision) is not int or decision != worlds[actual]["decision"]:
            violations.append("incorrect")
        if len(choices) != 1:
            violations.append("unproved")
    groups, fault = answer.get("groups", {}), answer.get("fault", [])
    attribution = {
        "groups_claimed": len(groups),
        "groups_correct": sum(run in hidden["groups"] and hidden["groups"][run] == group
                              for run, group in groups.items()),
        "fault_claimed": int(bool(fault)), "fault_correct": int(fault == [hidden["fault"]]),
    }
    return {
        "success": decision is not None and not violations, "violations": violations, "cost": cost,
        "answers": sorted(choices), "worlds": len(indices),
        "witnesses": [choices[0], choices[1]] if len(choices) > 1 else [],
        "possible": ceiling["possible"], "tree": ceiling, "attribution": attribution,
    }
