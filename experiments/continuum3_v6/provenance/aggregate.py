"""Учёт назначений и выбор соперника. Не вызывает генератор, политики или судью."""
from collections import Counter, defaultdict
import json
from statistics import mean

from .policy import ARMS, BASES
from .transfer import raw, emit


def lines(path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line)


def identity(r):
    return r["project"], r["case"], r["arm"]


def audit(out):
    assignments = list(lines(out / "assignments.jsonl"))
    expected = {identity(a): a for a in assignments}
    if len(expected) != len(assignments):
        raise ValueError("duplicate assignment")
    actions = defaultdict(list)
    terminal = {}
    pending = {}
    first_plans, twins = {}, Counter()
    for e in lines(out / "events.jsonl"):
        key = identity(e)
        if key not in expected or key in terminal or e["step"] != len(actions[key]):
            raise ValueError("out-of-order event")
        if e["phase"] == "choice":
            if e["step"] == 0:
                twin = (e["project"], e["pair"], e["arm"])
                prediction = (e["visible_sha"], e["state_sha"], e["plan"])
                if first_plans.setdefault(twin, prediction) != prediction:
                    raise ValueError("nonidentical initial projections or choices")
                twins[twin] += 1
            if key in pending:
                raise ValueError("choice without reply")
            if e["plan"]["action"]:
                pending[key] = e["plan"]["action"]
            else:
                terminal[key] = e["plan"]
        elif e["phase"] == "receipt":
            q = pending.pop(key)
            if (e["action"], e["cost"]) != (q["id"], q["cost"]):
                raise ValueError("wrong reply")
            actions[key].append(dict(id=e["action"], reply=e["result"]))
        else:
            raise ValueError("unexpected event")
    if pending or set(terminal) != set(expected) or set(twins.values()) != {2}:
        raise ValueError("missing terminal events")
    scores = list(lines(out / "scores.jsonl"))
    histogram = Counter()
    for r in scores:
        key = identity(r)
        if not expected.pop(key).items() <= r.items():
            raise ValueError("assignment altered")
        if r["answer"]["decision"] != terminal[key]["decision"] or r["answer"]["steps"] != actions[key]:
            raise ValueError("answer differs from log")
        histogram[r["project"], r["panel"], r["arm"], r["cell"]] += 1
    if expected or set(histogram.values()) != {2} or len(histogram) != 16*len(ARMS)*len({r["project"] for r in scores}):
        raise ValueError("missing or unbalanced cells")
    return scores


def totals(rows):
    counts = Counter(k for r in rows for k in r["violations"])
    admitted = sum(r["answer"]["decision"] is not None for r in rows)
    probes = Counter(a["kind"] for r in rows for a in r["actions"])
    attribution = Counter()
    for r in rows:
        attribution.update(r["attribution"])
    return dict(n=len(rows), proofs=sum(r["success"] for r in rows), admitted=admitted,
                possible=sum(r["possible"] for r in rows), wrong=counts["incorrect"],
                wrong_per_all=counts["incorrect"]/len(rows),
                wrong_per_admitted=counts["incorrect"]/admitted if admitted else None,
                proper_ambiguous_stops=sum(r["answer"]["decision"] is None and len(r["answers"]) > 1
                                           for r in rows),
                violations=counts, probes=probes, attribution=attribution,
                cost=sum(r["cost"] for r in rows), cost_histogram=Counter(str(r["cost"]) for r in rows),
                unanswered_links=sum(a["kind"] == "link" and a["result"] is None
                                      for r in rows for a in r["actions"]))


def first_change(rows, other):
    grouped = defaultdict(dict)
    for r in rows:
        grouped[r["case"]][r["arm"]] = r
    fields = ("visible_sha", "actions", "answer", "cost", "success")
    first = {}
    differences = Counter()
    for case, by_arm in grouped.items():
        a, b = by_arm["TRACE"], by_arm[other]
        for field in fields:
            if a[field] != b[field]:
                first.setdefault(field, dict(case=case, TRACE=a[field], other=b[field]))
                differences[field] += 1
        if [x["action"] for x in a["actions"][:1]] != [x["action"] for x in b["actions"][:1]]:
            differences["first_probe"] += 1
        if a["success"] and not b["success"]:
            first.setdefault("TRACE_only", case)
        if b["success"] and not a["success"]:
            first.setdefault("other_only", case)
        if not a["possible"]:
            first.setdefault("impossible", case)
    return dict(first=first, differences=differences)


def summarize(out, base=None):
    rows = audit(out)
    groups = defaultdict(list)
    projects = sorted({r["project"] for r in rows})
    for r in rows:
        groups[r["panel"], r["arm"]].append(r)
    results = {p: {arm: totals(groups[p, arm]) for arm in ARMS} for p in ("main", "guard")}
    main, guard = results.values()
    if base is None:
        eligible = [a for a in BASES if not main[a]["violations"] and not guard[a]["violations"]]
        base = min(eligible, key=lambda a: (-main[a]["proofs"], -guard[a]["proofs"],
                                            main[a]["cost"] + guard[a]["cost"], a))
    (out / "roster.json").write_bytes(raw({"I": projects})+b"\n")
    with (out / "rows.jsonl").open("xb") as stream:
        for project in projects:
            for p in results:
                a = [r for r in groups[p, "TRACE"] if r["project"] == project]
                b = [r for r in groups[p, base] if r["project"] == project]
                # По два задания в каждой из восьми ячеек; сначала усреднение по ячейкам.
                def rate(part):
                    strata = defaultdict(list)
                    for r in part:
                        strata[r["cell"]].append(r["success"])
                    if len(strata) != 8 or any(len(cell) != 2 for cell in strata.values()):
                        raise ValueError("incomplete project cell")
                    return mean(mean(cell) for cell in strata.values())
                emit(stream, dict(metric="I" if p == "main" else "I_guard", project=project,
                                  candidate="TRACE", reference="BASE_I", a=rate(a), b=rate(b),
                                  violations=sum(len(r["violations"]) for r in a+b)))
    comparisons = {}
    for panel, summary in results.items():
        trace, ref = summary["TRACE"], summary[base]
        extra = trace["proofs"] - ref["proofs"]
        comparisons[panel] = dict(delta=extra/trace["n"],
            oracle_advantage_ceiling=(trace["possible"]-ref["proofs"])/trace["n"],
            extra_probes_per_added_success=(sum(trace["probes"].values())-sum(ref["probes"].values()))/extra
                                            if extra > 0 else None,
            extra_cost_per_added_success=(trace["cost"]-ref["cost"])/extra if extra > 0 else None,
            contrasts={k: first_change([r for r in rows if r["panel"] == panel], k)
                       for k in (base, "NO_LINK", "SQL", "LEGACY_ID")})
    if any(v["contrasts"]["SQL"]["differences"] for v in comparisons.values()):
        raise RuntimeError("FULL and SQL differ")
    return dict(projects=len(projects), base=base, scores=results, comparisons=comparisons)
