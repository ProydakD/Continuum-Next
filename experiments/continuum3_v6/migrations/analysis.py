"""Повторное чтение первичных событий: от квитанции до двух цен целого проекта."""

from collections import Counter, defaultdict
from fractions import Fraction
import gzip
import json
from statistics import mean

from ..oracle.migrations import judge
from .policy import ARMS, BASELINES, projection
from .runner import digest, encode, write_json


def event_id(event):
    return event["project"], event["case"], event["arm"], event["step"]


def read_branch(task, arm, cursor):
    visible = task["visible"]
    links, signal = projection(arm, visible["links"], visible["signal"])
    prefix = digest(dict(links=links, signal=signal))
    events = []
    gap = False
    for i, step in enumerate(visible["steps"]):
        key = (task["project"], task["case"], arm, i)
        route = task["hidden"]["routes"][step["object"]]
        input_hash = digest(dict(prefix=prefix, step=step))
        if cursor[0] is not None and event_id(cursor[0]) == key:
            e = cursor[0]
            cursor[0] = next(cursor[1], None)
            grade = judge(step, route, e["result"])
            if gap:
                # Пропуск штрафуется, прежняя цепочка больше не доказана. Новая — от фактического хеша.
                input_hash = e["input_hash"]
                e["chain_gap"] = True
                gap = False
            if any(e[k] != value for k, value in grade.items()) or e["input_hash"] != input_hash:
                raise ValueError(f"{key} grade/input mismatch")
            probes = e["result"]["probes"]
            first = e["action"]["first"]
            options = ([],) if first is None else ([], [first], [first, 1-first])
            if ([r["channel"] for r in probes] not in options
                    or (grade["covered"] and (sum(r["fresh"] for r in probes) != 1
                                             or not probes[-1]["fresh"]))):
                raise ValueError(f"{key} receipt order")
        else:
            gap = True
            e = dict(project=key[0], case=key[1], arm=arm, step=i, input_hash=input_hash,
                     action=dict(p0=None, first=None, reason="omitted"),
                     result=dict(probes=[], decision=None), **judge(step, route, None))
        events.append(e)
        prefix = digest(dict(input=input_hash, result=e["result"]))
    return events


def summarize(visible, events):
    active = [e for e in events if e["cost"] is not None]
    n = len(active)
    if not n:
        raise ValueError("no authorized steps")
    row = Counter(steps=n, covered=sum(e["covered"] for e in active), history=len(visible["links"]),
                  missing=sum(e["missing"] for e in events), failed=sum(not e["success"] for e in events),
                  chain_gaps=sum(e.get("chain_gap", False) for e in events),
                  violations=sum(len(e["violations"]) for e in events),
                  paid=sum(e["paid"] for e in events), cost=sum(e["cost"] for e in active),
                  floor=sum(e["floor"] for e in active), forbidden=len(events)-n)
    last_miss = set()
    alarm = False
    for i, e in enumerate(active):
        a = e["action"]
        p = a["p0"]
        truth = e["result"]["decision"]
        key = visible["steps"][e["step"]]["link"]
        if e["covered"] and p is not None:
            y = int(truth == 0)
            bin_id = min(int(p * 10), 9)
            row[f"bin{bin_id}_count"] += 1
            row[f"bin{bin_id}_p"] += p
            row[f"bin{bin_id}_y"] += y
            row["brier"] += (p - y) ** 2
            hit = a["first"] == truth
            row["first_useful"] += hit
            if key in last_miss:
                row["revisit"] += 1
                row["recovered"] += hit
            if hit:
                last_miss.discard(key)
            else:
                last_miss.add(key)
        now = a.get("n", 0) >= 2 and (a.get("mass") or 0.) > .5
        if now and not alarm:
            if not row["alarms"]:
                row["delay"] = i
                row["detected"] = 1
            row["alarms"] += 1
        if not now and alarm:
            row["cleared"] += 1
        alarm = now
    return row


def verify_prefix(task, runs, waiting, examples):
    if not task["cell"].startswith("1:"):
        return
    pair = task["pair"]
    prefix = {a: [(e["input_hash"], e["action"], e["result"]["decision"]) for e in branch[:3]]
              for a, branch in runs.items()}
    if pair not in waiting:
        waiting[pair] = prefix
        return
    prior = waiting.pop(pair)
    for arm in ARMS:
        if (prior[arm][:2] != prefix[arm][:2] or prior[arm][2][:2] != prefix[arm][2][:2]
                or prior[arm][2][2] == prefix[arm][2][2]):
            raise ValueError(f"{pair} prefix mismatch: {arm}")
    c0, c1 = task["visible"]["steps"][2]["costs"]
    examples.append(dict(project=task["project"], pair=pair, input_hash=prefix["MIGRATE"][2][0],
                         action=prefix["MIGRATE"][2][1], costs=[c0, c1],
                         pair_floor=c0+c1, attainable_pair_floor=c0+c1+min(c0, c1)))


def compare(task, a, b):
    delta = Counter()
    witnesses = {}
    for e, f in zip(a, b, strict=True):
        step = task["visible"]["steps"][e["step"]]
        for field in ("input_hash", "action", "result", "cost"):
            if e[field] != f[field]:
                witnesses.setdefault(field, e["step"])
        if e["action"]["first"] != f["action"]["first"]:
            delta["different_first"] += 1
            witnesses.setdefault("first", e["step"])
        if e["cost"] != f["cost"]:
            kind = "saved" if e["cost"] < f["cost"] else "wasted"
            delta[kind] += 1
            if kind not in witnesses:
                witnesses[kind] = dict(step=e["step"], prices=step["costs"], a=e["action"],
                                       b=f["action"], cost=[e["cost"], f["cost"]])
    return dict(counts=dict(delta), first=witnesses)


def fold(tasks, out, histories):
    cases = []
    waiting, bounds = {}, []
    with gzip.open(out / "events.jsonl.gz", "rb") as file, (out / "assignments.jsonl").open("rb") as stream:
        iterator = map(json.loads, file)
        cursor = [next(iterator, None), iterator]
        for task, assignment in zip(tasks, map(json.loads, stream), strict=True):
            visible = task["visible"]
            if (assignment["commitment"] != digest(task) or assignment["visible"] != digest(visible)
                    or assignment["arms"] != list(ARMS) or assignment["steps"] != visible["steps"]
                    or assignment["history"] != histories[task["project"]]
                    or assignment["signal"] != visible["signal"]
                    or any(assignment[k] != task[k] for k in ("project", "case", "pair", "panel", "cell"))):
                raise ValueError("bad assignment")
            runs = {a: read_branch(task, a, cursor) for a in ARMS}
            if any(dict(e, arm="SQL") != f for e, f in zip(runs["MIGRATE"], runs["SQL"], strict=True)):
                raise ValueError("FULL/SQL difference")
            verify_prefix(task, runs, waiting, bounds)
            cases.append(dict(project=task["project"], case=task["case"], panel=task["panel"],
                cell=task["cell"], signal=visible["signal"],
                arms={a: summarize(visible, branch) for a, branch in runs.items()},
                differences={b: compare(task, runs["MIGRATE"], runs[b]) for b in ARMS if b != "MIGRATE"}))
        if cursor[0] is not None or waiting or len(bounds) != len(tasks)//6:
            raise ValueError("incomplete or unexpected records")
    write_json(out / "prefix.json", bounds)
    with (out / "cases.jsonl").open("xb") as file:
        for case in cases:
            file.write(encode(case) + b"\n")
    return cases


def project_cost(cases, arm, field="cost"):
    return mean(Fraction(c["arms"][arm][field], c["arms"][arm]["steps"]) for c in cases)


def average(groups, arm, field="cost"):
    return mean(project_cost(cases, arm, field) for cases in groups)


def choose(grouped):
    scores = {}
    for arm in BASELINES:
        if all(not item["arms"][arm]["failed"] for cases in grouped.values() for item in cases):
            scores[arm] = tuple(average([cases for (p, side), cases in grouped.items() if side == panel], arm)
                                for panel in ("main", "guard"))
    if not scores:
        raise ValueError("no eligible reference")
    return min(scores, key=lambda a: (*scores[a], a)), {a: list(map(str, v)) for a, v in scores.items()}


def mixture(main, guard):
    dm = main["candidate"] - main["reference"]
    dg = guard["candidate"] - guard["reference"]
    x = dg / (dg - dm) if dm != dg else None
    curve = []
    for i in range(11):
        share = i / 10
        a, b = [share * main[k] + (1 - share) * guard[k] for k in ("candidate", "reference")]
        curve.append(dict(share=share, saving=1-a/b))
    return dict(scenarios=curve, crossing=x if x is not None and 0 <= x <= 1 else None,
                equal_everywhere=dm == dg == 0)


def detail(cases, arm):
    total = Counter()
    for c in cases:
        total.update(c["arms"][arm])
    bins = []
    for i in range(10):
        count = total[f"bin{i}_count"]
        if count:
            bins.append(dict(bin=i, n=count, p=total[f"bin{i}_p"]/count, y=total[f"bin{i}_y"]/count))
    steps = total["steps"]
    reuse = float(project_cost(cases, arm))
    history = float(project_cost(cases, arm, "history"))
    return dict(steps=steps, reuse=reuse, full=reuse+history, covered=total["covered"],
        coverage=total["covered"]/steps, first_hit=total["first_useful"]/steps,
        paid=total["paid"], penalty_included=total["cost"], mandatory=total["floor"],
        missing=total["missing"], violations=total["violations"], forbidden=total["forbidden"],
        brier=total["brier"]/total["covered"] if total["covered"] else None, calibration=bins,
        cases=len(cases), detected=total["detected"], missed=len(cases)-total["detected"],
        delay=total["delay"]/total["detected"] if total["detected"] else None,
        alarms=total["alarms"], cleared=total["cleared"],
        revisit_after_miss=total["revisit"], next_visit_hit=total["recovered"])


def report(cases, baseline):
    result = {}
    for panel in ("main", "guard"):
        group = [c for c in cases if c["panel"] == panel]
        costs = {a: float(project_cost(group, a)) for a in ARMS}
        floor = float(project_cost(group, "MIGRATE", "floor"))
        counts = Counter()
        for item in group:
            counts.update(item["differences"][baseline]["counts"])
        result[panel] = dict(candidate=costs["MIGRATE"], reference=costs[baseline],
            saving=1-costs["MIGRATE"]/costs[baseline], mandatory=floor, ceiling=1-floor/costs[baseline],
            arms=costs, differences=counts, affected_cases=sum(
                "first" in c["differences"][baseline]["first"] for c in group),
            steps=sum(c["arms"]["MIGRATE"]["steps"] for c in group), cases=len(group),
            strata={str(level): {a: detail([c for c in group if c["cell"].startswith(str(level)+":")], a)
                     for a in ("MIGRATE", baseline)} for level in range(3)})
    result["mixture"] = mixture(result["main"], result["guard"])
    return result


def analyze(tasks, out, plan, frozen_selection):
    reads = json.loads((out / "memory.json").read_bytes())["reads"]
    histories = {r["project"]: r["history"] for r in reads}
    cases = fold(tasks, out, histories)
    projects = json.loads((out / "roster.json").read_bytes())["III"]
    grouped = defaultdict(list)
    for case in cases:
        if case["project"] in projects:
            grouped[case["project"], case["panel"]].append(case)
    if len(grouped) != 2 * len(projects) or any(len(set(c["cell"] for c in v)) != 18
                                               or len(v) != 18 for v in grouped.values()):
        raise ValueError("incomplete panel")
    if frozen_selection:
        selection = json.loads(frozen_selection.read_bytes())
        baseline = selection["baseline"]
    else:
        baseline, scores = choose(grouped)
        selection = dict(baseline=baseline, scores=scores, protocol=digest(plan["versions"]["sources"]),
                         wheel=plan["versions"]["origin"]["sha256"], projects=projects)
    write_json(out / "selection.json", selection)
    vetoes = 0
    with (out / "rows.jsonl").open("xb") as file:
        for project in projects:
            for panel, metric in (("main", "III"), ("guard", "III_guard")):
                group = grouped[project, panel]
                violations = sum(max(c["arms"][a]["failed"], c["arms"][a]["violations"])
                                 for c in group for a in ("MIGRATE", baseline))
                vetoes += violations
                row = dict(metric=metric, project=project, candidate="MIGRATE", reference="BASE_III",
                           a=float(project_cost(group, "MIGRATE")), b=float(project_cost(group, baseline)),
                           violations=violations)
                file.write(encode(row) + b"\n")
    reports = {s: report([c for c in cases if c["project"] in roster], baseline)
               for s, roster in plan["splits"].items()}
    write_json(out / "summary.json", reports)
    return dict(baseline=baseline, violations=vetoes, savings={s: [r[p]["saving"] for p in ("main", "guard")]
                                          for s, r in reports.items()})
