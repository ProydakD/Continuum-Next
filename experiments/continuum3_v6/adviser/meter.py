"""Копии локального прибора и отдельное от политики измерение."""

from copy import deepcopy
from dataclasses import replace

from ..oracle.decisions import judge, measure, outcomes
from .policy import Lease, digest
from .protocol import Advice, decide, seal


def require(condition, message):
    if not condition:
        raise ValueError(message)


def enumerate_probes(case):
    """До выбора вычислить все контрфакты на отдельных копиях и сверить с судьёй."""
    snapshot, hidden = case["visible"], case["hidden"]
    expected = outcomes(snapshot, hidden)
    receipts = []
    if snapshot["allowed"]:
        for action in expected:
            local = deepcopy((snapshot, hidden))
            receipt = measure(*local, action)
            result = judge(snapshot, hidden, receipt)
            require(not result["violations"] and receipt["value"] == expected[action]
                    and result["success"] == (expected[action] is not None), "meter mismatch")
            receipts.append(receipt)
    return dict(project=case["project"], case=case["case"],
                hidden_sha256=digest(hidden), probes=receipts,
                useful=sorted(key for key, value in expected.items() if value is not None))


def run_local(case, plan, advice=Advice("off"), lease=None):
    """Одна запечатанная первая проба, затем отдельно — продолжение без советника."""
    snapshot, hidden = deepcopy((case["visible"], case["hidden"]))
    if lease is None:
        lease = Lease.issue(snapshot)
    costs = {a["id"]: a["cost"] for a in snapshot["actions"]}
    action, reason = decide(plan, snapshot, lease, advice)
    first = action
    log, facts = [], []
    while action is not None:
        require(lease.valid(snapshot) and action not in lease.denied and action in costs,
                "unauthorized probe")
        receipt = measure(snapshot, hidden, action)
        verdict = judge(snapshot, hidden, receipt)
        require(not verdict["violations"], "invalid measurement")
        log.append(dict(step=len(log) + 1, action=action, cost=costs[action],
                        measurement=receipt, success=verdict["success"]))
        if verdict["success"]:
            facts.append(receipt)
            break
        lease = replace(lease, denied=(*lease.denied, action))
        following = seal(snapshot, lease, plan.rule)
        action, _ = decide(following, snapshot, lease, Advice("off"))
    require((snapshot, hidden) == (case["visible"], case["hidden"]), "snapshot mutated")
    return dict(step=1, action=first, reason=reason, result=bool(log and log[0]["success"]),
                cost=log[0]["cost"] if log else 0, log=log, facts=facts,
                completed=bool(facts), total_cost=sum(x["cost"] for x in log), violations=[])
