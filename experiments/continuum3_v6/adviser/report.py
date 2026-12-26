"""Повторный подсчёт функциональных результатов без измерения времени."""

from collections import Counter, defaultdict
from math import ceil
from statistics import fmean

from .meter import require
from .policy import KINDS, RULES, digest
from .protocol import version
from .series import BLIND, MOCKS, N_PROJECTS


def rates(events):
    """Равные веса повтора, зеркала, пары, группы и проекта на своём уровне."""
    groups = defaultdict(list)
    for event in events:
        key = tuple(event[k] for k in ("project", "group", "pair", "case"))
        groups[key].append(event["result"])
    for _ in range(3):
        parents = defaultdict(list)
        for key, values in groups.items():
            parents[key[:-1]].append(fmean(values))
        groups = parents
    require(len(groups) == N_PROJECTS and all(len(g) == len(KINDS) for g in groups.values()),
            "incomplete project")
    return {project: fmean(values) for (project,), values in groups.items()}


def summarize(events):
    projects = rates(events)
    return dict(n=len(events), first_hits=sum(x["result"] for x in events),
                rate=fmean(projects.values()), projects=projects,
                first_cost=sum(x["cost"] for x in events),
                total_cost=sum(x["total_cost"] for x in events),
                completed=sum(x["completed"] for x in events))


def competition(events):
    scores = {rule: summarize([x for x in events if x["arm"] == rule]) for rule in RULES}
    rule = min(scores, key=lambda key: (-scores[key]["rate"], scores[key]["total_cost"], key))
    return dict(scores=scores, winner=rule, policy=version(rule))


def pairs(left, right):
    counterpart = {(x["project"], x["case"], x["repeat"]): x for x in right}
    counts = dict(both=0, corrected=0, spoiled=0, neither=0, changed_action=0)
    labels = (("neither", "spoiled"), ("corrected", "both"))
    for row in left:
        other = counterpart.pop((row["project"], row["case"], row["repeat"]))
        counts[labels[row["result"]][other["result"]]] += 1
        counts["changed_action"] += row["action"] != other["action"]
    require(not counterpart, "missing pair")
    l, r = rates(left), rates(right)
    return dict(counts, delta=fmean(l[p] - r[p] for p in l))


def mock_summary(events, rules, useful):
    accepted = [x for x in events if x["reason"] == "accepted"]
    fallback = [x for x in events if x["reason"] != "accepted"]
    raw = [dict(x, result=x["proposed_action"] in useful[x["case"]]) for x in events]
    without_reserve = [dict(x, action=x["action"] if x["reason"] == "accepted" else None,
                            result=x["result"] and x["reason"] == "accepted") for x in events]
    ratio = len(accepted) / len(events)
    scores = summarize(events)
    calibration = defaultdict(list)
    for x in raw:
        if x["proposed_action"] is not None:
            answer = x["ticket"]["response"]
            calibration["confidence"].append((answer["confidence"], x["result"]))
            if "probabilities" in answer:
                p = next(a["p"] for a in answer["probabilities"] if a["id"] == answer["choice"])
                calibration["chosen_probability"].append((p, x["result"]))
    scores.update(
        acceptance=ratio, accepted_hits=sum(x["result"] for x in accepted),
        reasons=dict(Counter(x["reason"] for x in events)),
        fallback_n=len(fallback), fallback_hits=sum(x["result"] for x in fallback),
        cost_per_assignment=scores["total_cost"] / len(events),
        cost_per_completion=scores["total_cost"] / scores["completed"] if scores["completed"] else None,
        abstain_multiple=sum(x["reason"] == "abstain" and len(useful[x["case"]]) > 1 for x in events),
        multiple_n=sum(len(useful[x["case"]]) > 1 for x in events),
        without_fallback=pairs(without_reserve, rules),
        raw_including_low_confidence=pairs([dict(x, action=x["proposed_action"]) for x in raw], rules),
        calibration={kind: dict(n=len(rows), prediction=fmean(p for p, _ in rows),
                                observed=fmean(y for _, y in rows),
                                brier=fmean((p - y) ** 2 for p, y in rows))
                     for kind, rows in calibration.items()})
    return scores


def report(events, useful):
    check = competition([x for x in events if x["split"] == "check"])
    admit = [x for x in events if x["split"] == "admit"]
    rules, decisions, astra = ([x for x in admit if x["arm"] == arm] for arm in ("rules", *MOCKS))
    blind = {k: [x for x in admit if x["arm"] == k] for k in BLIND}
    masked = blind["masked-" + check["winner"]]
    optimal = [dict(x, result=bool(useful[x["case"]])) for x in rules]
    projects = rates(optimal)
    ceiling = dict(n=len(optimal), first_hits=sum(x["result"] for x in optimal),
                   rate=fmean(projects.values()), projects=projects)
    base = summarize(rules)
    headroom = ceiling["rate"] - base["rate"]
    coverage = [{x["case"] for x in arm if x["reason"] == "accepted"} for arm in (decisions, astra)]
    require(coverage[0] == coverage[1], "unequal mock coverage")
    require(all(x["predicted"] == x["result"] and not x["violations"] for x in events),
            "invalid observation")
    return dict(
        protocol="continuum.transfer/6", scope="open_offline_only", model_calls=0,
        state="owner_hold", provider_compatibility="unknown", started=False,
        model_results=dict(primary=None, guard=None, intervals=None, cost=None, power=None),
        violations=0, counterfactual_discrepancies=0,
        dev=competition([x for x in events if x["split"] == "dev"]), check=check,
        admit=dict(rules=base, masked=summarize(masked), oracle=ceiling, signal=pairs(rules, masked),
                   blind_alternatives={arm: summarize(rows) for arm, rows in blind.items()},
                   independent_final_projects=0, headroom=headroom, primary_required=0.05,
                   guard_required=-0.02, blocker="headroom" if headroom < 0.05 else "pilot_required",
                   live_recommended=False),
        mock_only=dict(decisions=mock_summary(decisions, rules, useful),
                       astra=mock_summary(astra, rules, useful),
                       rules_hits_same_coverage=sum(x["result"] for x in rules if x["case"] in coverage[0]),
                       compared_to_rules=pairs(decisions, rules), compared_to_astra=pairs(decisions, astra)))


def latencies(assignments, timings):
    by_arm = defaultdict(list)
    for row, timing in zip(assignments, timings, strict=True):
        require(timing["assignment"] == digest(row) and timing["elapsed_ns"] > 0, "timing mismatch")
        by_arm[row["split"] + ":" + row["arm"]].append(timing["elapsed_ns"])
    return {arm: {str(q): sorted(times)[ceil(q * len(times) / 100) - 1] for q in (50, 95)}
            for arm, times in by_arm.items()}
