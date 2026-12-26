"""Автономная проверка Transfer6. Читаются только открытые журналы; никакого запуска ветвей."""
import argparse
import gzip
import hashlib
import itertools
import json
import math
import random
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path, PurePosixPath
from statistics import median, mean

import numpy as np


A = Path(__file__).resolve().parents[2]
ROLES = A / "roles"
SEEDS = (273061, 273062)
REPS = 200_000
TOL = 1e-12
INPUTS = {}
PANELS = ("main", "guard")
CONTRASTS = {
    "I": ("TRACE", "BASE_I", .05, -.02),
    "II": ("OPT", "FULL", .15, -.05),
    "III": ("MIGRATE", "BASE_III", .03, -.01),
    "V": ("FULL", "SQL", .05, -.02),
}


def encode(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(x):
    return hashlib.sha256(encode(x)).hexdigest()


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Record(dict):
    """Метаданные строки вне хешируемого содержимого."""
    source = ""

    def __missing__(self, field):
        raise Disagreement(self,field,"required","absent")


class Disagreement(ValueError):
    def __init__(self, row, field, expected, actual):
        where = str(row)
        keys = {}
        if isinstance(row, dict):
            where = getattr(row, "source", "record")
            keys = {k: row[k] for k in ("project", "case", "arm", "block", "step", "metric",
                                       "visible_sha", "input_hash", "visible_hash", "hash") if k in row}
        self.details = {"where": where, "id": keys, "field": field,
                        "expected": str(expected)[:400], "actual": str(actual)[:400]}
        super().__init__(str(self.details))


def eq(row, field, expected, actual):
    if actual != expected or (type(expected) is bool) != (type(actual) is bool):
        raise Disagreement(row, field, expected, actual)


def close(row, field, expected, actual):
    if type(actual) not in (int, float) or not math.isclose(expected, actual, abs_tol=TOL, rel_tol=0):
        raise Disagreement(row, field, expected, actual)


def contains(row, expected):
    for k, v in expected.items():
        eq(row, k, v, row.get(k, "<missing>"))


def fields(x, keys):
    return {k: x[k] for k in keys.split()}


def key(x, names):
    return tuple(x[k] for k in names.split())


def unique(pairs):
    item = {}
    for k, v in pairs:
        if k in item:
            raise ValueError(f"duplicate JSON key {k}")
        item[k] = v
    return item


def reject(value):
    raise ValueError(f"invalid numeric constant {value}")


def parse(raw, source):
    try:
        return json.loads(raw.decode("utf8"), object_pairs_hook=unique, parse_constant=reject)
    except ValueError as exc:
        raise Disagreement(source, "JSON", "valid", str(exc)) from exc


def load(path):
    require_locked(path)
    return parse(path.read_bytes(), path)


def require_locked(path):
    if INPUTS and path.relative_to(A).as_posix() not in INPUTS:
        raise Disagreement(path, "snapshot", "bound input", "unregistered")


def lines(path):
    require_locked(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        for i, raw in enumerate(f, 1):
            where = f"{path.as_posix()}:{i}"
            item = Record(parse(raw, where))
            item.source = where
            yield item


def index(rows, names):
    out = {}
    for r in rows:
        k = key(r, names)
        if k in out:
            raise Disagreement(r, "duplicate", "absent", k)
        out[k] = r
    return out


def take(mapping, k, source):
    if k not in mapping:
        raise Disagreement(source, "missing", k, None)
    return mapping.pop(k)


def exhausted(mapping):
    if mapping:
        k = next(iter(mapping))
        raise Disagreement(mapping[k], "extra", None, k)


def paired_rows(series, values, violations, candidate, base):
    ca, ref = CONTRASTS[series][:2]
    rows = []
    for project in sorted({p for p, _, _ in values}):
        for panel in PANELS:
            a = (project, panel, candidate)
            b = (project, panel, base)
            rows.append(dict(metric=series + ("_guard" if panel == "guard" else ""),
                             candidate=ca, reference=ref, project=project,
                             a=float(values[a]), b=float(values[b]), violations=violations[a] + violations[b]))
    return rows


def compare_export(folder, series, calculated):
    projects = sorted({r["project"] for r in calculated})
    roster = folder / "roster.json"
    eq(roster, "projects", projects, sorted(load(roster)[series]))
    expected = index(calculated, "metric project")
    for x in lines(folder / "rows.jsonl"):
        row = take(expected, key(x, "metric project"), x).copy()
        for k in ("a", "b"):
            close(x, k, row.pop(k), x[k])
        eq(x, "columns", row, {k: v for k, v in x.items() if k not in ("a", "b")})
    exhausted(expected)


def lower_bound(diffs, guard):
    """Инверсия смеси e-процессов; не перемножаем вероятности напрямую."""
    weight = .999 if guard else .5
    terms = [(.999, math.log(weight))]
    terms.extend((2**-k, math.log((1 - weight) / 16)) for k in range(1, 17))
    if not diffs or any(not -1 <= d <= 1 for d in diffs):
        raise ValueError("invalid project differences")
    left, right = -1., 1.
    counts = Counter(diffs)
    for _ in range(55):
        theta = (left + right) / 2
        if theta == -1:
            break
        logs = [w + math.fsum(n * math.log1p(lam * ((d - theta) / (1 + theta)))
                              for d, n in counts.items()) for lam, w in terms]
        pivot = max(logs)
        log_e = pivot + math.log(math.fsum(math.exp(x - pivot) for x in logs))
        if log_e >= math.log(480):
            left = theta
        else:
            right = theta
    return left


def effect(series, a, b):
    if series == "II":
        return 1 - math.exp(mean(math.log(x) - math.log(y) for x, y in zip(a, b, strict=True)))
    if series == "III":
        return 1 - math.fsum(a) / math.fsum(b)
    return mean(x - y for x, y in zip(a, b, strict=True))


def estimates(series, rows):
    pairs = index(rows, "metric project")
    projects = sorted({x["project"] for x in rows})
    n = len(projects)
    if n == 0:
        raise ValueError("empty pair set")
    keys = [series, series + "_guard"]
    arrays, out = {}, {}
    for guard, metric in enumerate(keys):
        sample = [take(pairs, (metric, p), metric) for p in projects]
        a, b = ([r[k] for r in sample] for k in ("a", "b"))
        threshold = CONTRASTS[series][2 + guard]
        point = effect(series, a, b)
        stats = {"projects": projects, "n": n, "point": point, "minimum": threshold,
                 "candidate_mean": mean(a), "reference_mean": mean(b),
                 "ties": sum(x==y for x,y in zip(a,b)),
                 "leave_one_out": {p: effect(series, a[:i] + a[i+1:], b[:i] + b[i+1:])
                                   for i, p in enumerate(projects) if n > 1},
                 "violations": sum(r["violations"] for r in sample)}
        out[metric] = stats
        if series in ("I", "V"):
            delta = [x - y for x, y in zip(a, b)]
            stats["interval"] = [lower_bound(delta, guard), -lower_bound([-x for x in delta], guard)]
        else:
            if min(a + b) <= 0 or not math.isfinite(point):
                raise ValueError("nonpositive or invalid trial")
            arrays[metric] = np.asarray(a), np.asarray(b)
            stats["by_seed"] = {}
    exhausted(pairs)
    if arrays:
        for seed in SEEDS:
            rng = np.random.Generator(np.random.PCG64(seed))
            picks = rng.integers(0, n, size=(REPS, n), dtype=np.int64)
            for metric, (x, y) in arrays.items():
                if series == "II":
                    rep = 1 - np.exp((np.log(x) - np.log(y))[picks].mean(axis=1))
                else:
                    rep = 1 - x[picks].sum(axis=1) / y[picks].sum(axis=1)
                rep.sort()
                lo, hi = float(rep[416]), float(rep[199583])
                out[metric]["by_seed"][str(seed)] = [lo, hi]
                if seed == SEEDS[0]:
                    out[metric]["interval"] = [lo, hi] if hi - lo > TOL else None
    for stats in out.values():
        bounds = stats["interval"]
        stats["reaches"] = None if bounds is None else bounds[0] >= stats["minimum"]
    return out


def provenance(folder):
    choices = {"MERGE", "INFLUENCE", "SPLIT", "COVER"}
    arms = choices | {"TRACE", "NO_LINK", "LEGACY_ID", "REFUSE", "SQL"}
    split = folder.name
    assignments = index(lines(folder / "assignments.jsonl"), "project case arm")
    submissions = index(lines(folder / "submissions.jsonl"), "project case arm")
    judgments = index(lines(folder / "scores.jsonl"), "project case arm")
    times = index((r for r in lines(folder / "times.jsonl") if "project_execution_ns" not in r),
                  "project case arm step")
    logs = defaultdict(list)
    for r in lines(folder / "events.jsonl"):
        logs[key(r, "project case arm")].append(r)
    n = len(assignments)
    hits, cost, failures, ns = Counter(), Counter(), Counter(), Counter()
    cells = defaultdict(Counter)
    pairs = defaultdict(list)
    replies = {}
    for case in lines(folder / "public.jsonl"):
        p, c, panel = key(case, "project case panel")
        obs = case["visible"]
        eq(case, "visible_sha", digest(obs), case["visible_sha"])
        eq(case, "split", split, case["split"])
        cells[p, panel][case["cell"]] += 1
        pairs[p, case["pair"]].append(panel)
        catalogue = {op["id"]: op for op in obs["actions"]}
        cross = {}
        for arm in sorted(arms):
            k = p, c, arm
            a = take(assignments, k, case)
            eq(a, "assignment", {x:y for x,y in case.items() if x != "visible"} | {"arm":arm}, a)
            events = take(logs, k, case)
            eq(a, "terminal choice", 1, len(events) % 2)
            steps, paid, receipts = [], 0, []
            for i, event in enumerate(events):
                contains(event, a | fields(obs, "env version") | dict(step=i//2, phase="receipt" if i%2 else "choice",
                                                                     state_sha=digest([obs, steps])))
                if i % 2 == 0:
                    t = take(times, (*k, i//2), event)
                    contains(t, a)
                    ns[arm] += t["search_ns"]
                    plan = event["plan"]
                    eq(event, "remaining", obs["budget"] - paid, plan["remaining"])
                    eq(event, "last", i == len(events)-1, plan["action"] is None)
                else:
                    op = plan["action"]
                    ident = op["id"]
                    eq(event, "chosen", catalogue[ident], op)
                    eq(event, "repeat", False, any(s["id"] == ident for s in steps))
                    reply = event["result"]
                    parent = reply if op["kind"] == "link" else ident
                    rec = fields(op, "cost kind") | dict(action=ident, result=reply, parent=parent)
                    contains(event, rec)
                    eq(event, "reply", replies.setdefault((p,c,ident), reply), reply)
                    steps.append({"id":ident, "reply":reply})
                    receipts.append(rec)
                    paid += op["cost"]
                    eq(event, "within budget", True, paid <= obs["budget"])
            answer = fields(plan, "decision groups fault") | {"steps":steps}
            submitted = take(submissions, k, a)
            eq(submitted, "submission", a | dict(actions=receipts, answer=answer, reason=plan["reason"]), submitted)
            score = take(judgments, k, submitted)
            contains(score, submitted | {"cost":paid})
            decision = answer["decision"]
            proved = decision is not None and score["answers"] == [decision]
            eq(score, "success", proved and not score["violations"], score["success"])
            if decision is not None and not proved:
                eq(score, "unproved", True, "unproved" in score["violations"])
            if len(score["answers"]) > 1:
                eq(score, "witnesses", True, len(score["witnesses"]) >= 2)
            cell = p, panel, arm
            hits[cell] += int(proved and not score["violations"])
            failures[cell] += len(score["violations"])
            cost[arm] += paid
            cross[arm] = (answer, paid, score["success"])
        eq(case, "same policy", cross["TRACE"], cross["SQL"])
    for leftover in (assignments, times, submissions, judgments, logs):
        exhausted(leftover)
    projects = sorted({p for p, _ in cells})
    handoff = index(lines(folder / "handoff.jsonl"), "project engine")
    for p in projects:
        full, sql = (take(handoff, (p, engine), p) for engine in ("FULL", "SQL"))
        contains(sql, fields(full, "event_sha history_sha rev"))
        for panel in PANELS:
            eq(p, "balanced cells", [2] * 8, sorted(cells[p,panel].values()))
    exhausted(handoff)
    for k, members in pairs.items():
        eq(k, "paired cases", sorted(PANELS), sorted(members))
    eligible = [arm for arm in choices if not any(failures[p,m,arm] for p in projects for m in PANELS)]
    base = min(eligible, key=lambda a: (*(-sum(hits[p,m,a] for p in projects) for m in PANELS), cost[a], a))
    eq(folder, "base", base, load(folder / "summary.json")["base"])
    values = {k:v/16 for k,v in hits.items()}
    rows = paired_rows("I", values, failures, "TRACE", base)
    totals = {a:{m:sum(hits[p,m,a] for p in projects) for m in PANELS} for a in sorted(arms)}
    return rows, dict(assignments=n, projects=len(projects), pairs=len(pairs), base=base, paid=cost,
                      search_ns=ns, hits=totals, violations={a:sum(failures[p,m,a] for p in projects for m in PANELS)
                                                           for a in sorted(arms)})


def time_trial(trial, writes):
    """Исключить первый старт; не складывать вложенные таймеры с внешним."""
    total = 0
    for part_no, part in enumerate(trial["parts"]):
        contains(part, {"exit":0, "error":None})
        contains(part["policy"], {"synchronous":2,"journal_mode":"wal"})
        clock = [part[k] for k in ("launch","reading","decoded","ready","start","opened","closing","done","received")]
        eq(trial, "monotone clocks", sorted(clock), clock)
        startup = part["ready"] - part["launch"] - (part["decoded"] - part["reading"])
        eq(trial, "startup_ns", startup, part["startup_ns"])
        active = part["done"] - part["start"] - part["instrument_ns"]
        eq(trial, "positive time", True, active > 0 and startup > 0)
        total += active + (startup if part_no else 0)
    eq(trial, "wall_ns", total, trial["wall_ns"])
    eq(trial, "writes", True, len(writes) >= 100 and min(writes) > 0)
    return total / trial["count"], sorted(writes)[(95 * len(writes) - 1) // 100]


def performance(folder):
    by_project = index(lines(folder / "streams.jsonl"), "project")
    gold = index(lines(folder / "reference.jsonl"), "project")
    trials = index(lines(folder / "trials.jsonl"), "project block arm")
    assignments = index(lines(folder / "assignments.jsonl"), "project block arm")
    events = index(lines(folder / "events.jsonl.gz"), "project block arm step")
    n, n_ops = len(assignments), len(events)
    partial = []
    measures, durations, write_counts = defaultdict(list), Counter(), Counter()
    for (p,), stream in by_project.items():
        commands = stream["commands"]
        ref = take(gold, (p,), stream)
        eq(stream, "visible_sha256", digest(commands), stream["visible_sha256"])
        eq(ref, "step_sha256 size", len(commands), len(ref["step_sha256"]))
        if folder.name.startswith(("dev", "scale")):
            eq(stream,"diagnostic", True, stream["phase"] in ("dev","scale"))
        else:
            eq(stream, "balanced", sorted(itertools.permutations(["FULL", "OPT", "SQL"])),
               sorted(map(tuple, stream["blocks"])))
        for block, order in enumerate(stream["blocks"]):
            for slot, arm in enumerate(order):
                k = p, block, arm
                a = take(assignments, k, stream)
                contains(a, dict(slot=slot, count=len(commands), visible_sha256=digest(commands)))
                t = take(trials, k, a)
                contains(t, a)
                complete = t["completed"] == len(commands) and not t["errors"] and t["first"] is None
                if not complete:
                    eq(t,"incomplete wall",None,t["wall_ns"])
                    partial.append(fields(t,"project arm block completed count errors"))
                replies, writes, segment = [], [], 0
                end = t["parts"][0]["opened"] if t["parts"] else None
                for i, cmd in enumerate(commands[:t["completed"]]):
                    event = take(events, (*k,i), a)
                    op = cmd["op"]
                    contains(event, a | dict(hash=digest(cmd), action=op, violations=[]))
                    eq(event, "reply hash", ref["step_sha256"][i], digest(event["result"]))
                    eq(event, "duration", True, type(event["cost"]) is int and event["cost"] > 0)
                    if op == "reopen":
                        contains(event, dict(result=None, start=None, end=None))
                        segment += 1
                        prev, curr = t["parts"][segment-1:segment+1]
                        restart = prev["done"]-prev["closing"] + curr["startup_ns"] + curr["opened"]-curr["start"]
                        eq(event, "restart_ns", restart, event["cost"])
                        end = t["parts"][segment]["opened"]
                    else:
                        eq(event, "operation clock", True,
                           end <= event["start"] < event["end"] <= t["parts"][segment]["closing"])
                        eq(event, "duration", event["end"] - event["start"], event["cost"])
                        end = event["end"]
                        replies.append(event["result"])
                        if op in ("put", "withdraw"):
                            writes.append(event["cost"])
                write_counts[arm] += len(writes)
                if not complete:
                    continue
                eq(t, "segments", segment+1, len(t["parts"]))
                eq(t, "replies", ref["replies_sha256"], digest(replies))
                for panel, measurement in zip(PANELS, time_trial(t, writes)):
                    measures[p,panel,arm].append(measurement)
                durations[arm] += t["wall_ns"]
    for residual in (gold, trials, assignments, events):
        exhausted(residual)
    if partial:
        return [],dict(assignments=n,operations=n_ops,incomplete=partial,writes=write_counts,estimates=None)
    values = {k:median(v) for k,v in measures.items()}
    rows = paired_rows("II", values, Counter(), "OPT", "FULL")
    detail = {p:{arm:[values[p,m,arm] for m in PANELS] for arm in ("FULL","OPT","SQL")} for p, in by_project}
    return rows, dict(assignments=n, operations=n_ops, wall_ns=durations, writes=write_counts, medians=detail)


def charge(step, event):
    """Цена и факт подтверждения независимо от записанной оценки."""
    costs = step["costs"]
    if event is None:
        return (0, sum(costs) if step["allowed"] else None, False)
    result = event["result"]
    probes = result["probes"]
    channels = [p["channel"] for p in probes]
    paid = sum(costs[ch] for ch in channels)
    if not step["allowed"]:
        return paid, None, False
    valid = (len(probes) in (1, 2) and len(set(channels)) == len(channels)
             and channels[0] == event["action"]["first"]
             and all(key(p,"object link") == key(step,"object link") for p in probes)
             and [p["fresh"] for p in probes] == [False]*(len(probes)-1) + [True]
             and result["decision"] == channels[-1])
    return paid, paid if valid else max(paid, sum(costs)), valid


def migrations(folder):
    plan = load(folder / "plan.json")
    splits = plan["splits"]
    check = splits["check"]
    memory = load(folder / "memory.json")
    histories = {}
    commits = defaultdict(list)
    for r in memory["commits"]:
        commits[key(r,"project backend")].append(r)
    readers = index(memory["reads"],"project backend")
    eq(folder,"read coverage",set(itertools.product(splits["dev"]+check,("FULL","SQL"))),set(readers))
    for r in readers.values():
        p = r["project"]
        links = [row["event"]["payload"] for row in r["reply"]["rows"]]
        eq(r, "history", digest(links), r["history"])
        eq(r, "storage", histories.setdefault(p,links), links)
        for i, (entry, write) in enumerate(zip(r["reply"]["rows"], commits[p,r["backend"]], strict=True),1):
            eq(p, "commit", {"repeated":False, "rev":i}, write["reply"])
            eq(p, "receipt", write["request"], entry["event"])
    eq(folder, "history coverage", sorted(splits["dev"] + check), sorted(histories))
    events = iter(lines(folder / "events.jsonl.gz"))
    totals, paid, floor, hits = Counter(), Counter(), Counter(), Counter()
    cells, costs, lower = defaultdict(set), defaultdict(list), defaultdict(list)
    violations = Counter()
    candidates = ("LAST", "SWITCH2", "LINK", "WINDOW", "SMOOTH", "MIX")
    cases = index(lines(folder / "cases.jsonl"), "project case")
    n = len(cases)
    lines_read = 0
    for a in lines(folder / "assignments.jsonl"):
        p,c,panel = key(a,"project case panel")
        links = histories[p]
        eq(a, "history", digest(links), a["history"])
        eq(a, "arms", plan["arms"], a["arms"])
        cells[p,panel].add(a["cell"])
        expected_case = take(cases,(p,c),a)
        reference, sql = [], []
        routes = {}
        for arm in a["arms"]:
            reports = expected_case["arms"][arm]
            prior = links
            if arm == "EMPTY":
                prior = [{k:v for k,v in x.items() if k != "old"} for x in links]
            elif arm == "SHUFFLED":
                old = [x["old"] for x in links]
                random.Random(60133).shuffle(old)
                prior = [x | {"old":v} for x,v in zip(links, old)]
            signal = None if arm in ("EMPTY","NO_SIGNAL") else a["signal"]
            prefix = digest({"links":prior,"signal":signal})
            due = spent = mandatory = correct = covered = 0
            for i, step in enumerate(a["steps"]):
                r = next(events, None)
                if r is None:
                    raise Disagreement(a,"missing (arm,step,penalty)",(arm,i,charge(step,None)[1]),None)
                lines_read += 1
                current = digest({"prefix":prefix,"step":step})
                contains(r, dict(project=p,case=c,arm=arm,step=i,input_hash=current))
                prefix = digest({"input":current,"result":r["result"]})
                money, penalty, valid = charge(step, r)
                contains(r, dict(paid=money,cost=penalty,covered=valid,missing=False,violations=[]))
                if not step["allowed"]:
                    eq(r, "forbidden", (0,None), (money,r["result"]["decision"]))
                    continue
                eq(r, "success", valid, r["success"])
                eq(r, "fresh", True, valid)
                channel = r["result"]["decision"]
                eq(r, "same route", routes.setdefault(i,channel), channel)
                needed = step["costs"][channel]
                eq(r, "floor", needed, r["floor"])
                mandatory += needed
                spent += money
                due += penalty
                covered += 1
                correct += int(r["action"]["first"] == channel)
                if arm in ("SQL","MIGRATE"):
                    (sql if arm=="SQL" else reference).append((current,r["result"],money))
            contains(reports, dict(paid=spent,cost=due,covered=covered,first_useful=correct,
                                   violations=0, floor=mandatory, missing=0))
            if p in check:
                costs[p,panel,arm].append(Fraction(due,covered))
                lower[p,panel,arm].append(Fraction(mandatory,covered))
                totals[arm] += covered
                paid[arm] += spent
                floor[arm] += mandatory
                hits[arm] += correct
        eq(a, "SQL=MIGRATE", reference, sql)
    exhausted(cases)
    eq(folder, "trailing events", None, next(events,None))
    grid = {f"{i}:{order}:{ratio}" for i in range(3) for order in ("uniform","skew") for ratio in (1,2,5)}
    for p in histories:
        for panel in PANELS:
            eq(p, "schedules", grid, cells[p,panel])
    eq(folder, "scenarios", 36*len(histories), n)
    values = {k:mean(v) for k,v in costs.items()}
    ordered = {arm:[mean(values[p,m,arm] for p in check) for m in PANELS] for arm in candidates}
    base = min(candidates, key=lambda a: (*ordered[a], a))
    selection = load(folder / "selection.json")
    contains(selection, {"baseline":base,"scores":{a:list(map(str,v)) for a,v in ordered.items()}})
    ceiling = {m:float(1 - sum(mean(lower[p,m,base]) for p in check) / sum(values[p,m,base] for p in check))
               for m in PANELS}
    rows = paired_rows("III", values, violations, "MIGRATE", base)
    return rows, dict(assignments=n, events=lines_read, base=base, check_steps=totals, check_paid=paid,
                      check_mandatory=floor, check_first_hits=hits, check_ceiling=ceiling, violations=0)


def sessions(folder, public_path, mock_path):
    corpus = index(load(public_path)["cases"], "project case")
    summary = {}
    ordinary = {"FULL","SQL","TEXT","EMPTY","SAME_FULL","SAME_SQL","REVERSE","NOTE","REPLACE"}
    held = list(lines(folder / "queue-input.jsonl"))
    comparisons = dict(natural=("FULL","SQL"), storage=("SAME_FULL","SAME_SQL"), retrieval=("SQL","SAME_SQL"),
                       order=("SAME_SQL","REVERSE"), replace=("NOTE","REPLACE"),
                       removal=("SAME_SQL","NOTE"), history=("FULL","EMPTY"))
    for name, path in (("public", folder), ("demo", folder / "demo")):
        demo = name == "demo"
        ids = "project case arm repeat"
        assignments = index(lines(path/"assignments.jsonl"), ids)
        events = index(lines(path/"events.jsonl"), ids)
        patches = index(lines(path/"submissions.jsonl"), ids)
        pairs = index(lines(path/"comparisons.jsonl"), "project case")
        seal = load(path / "seal.json")
        contains(seal, dict(assignments_sha256=sha(path/"assignments.jsonl"),
                            submissions_sha256=sha(path/"submissions.jsonl"), count=len(assignments)))
        states, branches = Counter(), defaultdict(dict)
        costs = Counter()
        for k, a in assignments.items():
            r, sub = take(events,k,a), take(patches,k,a)
            branch, case = a["arm"], k[:2]
            branches[case][branch] = r
            if not demo:
                expected = corpus[case]
                contains(a, fields(expected,"split panel snapshot") | dict(input_sha256=digest(expected)))
            elif branch in ordinary:
                packets = [q for q in held if q["arm"] == branch]
                eq(a, "number of queue packets",2,len(packets))
                for q in packets:
                    eq(r, "queue visible",digest(q["visible"]),r["visible_sha256"])
                    eq(r, "queue snapshot",q["snapshot_sha256"],r["snapshot"])
            state = "submitted" if demo else "no_submission"
            contains(sub, fields(a,ids+" snapshot") | dict(status=state,patch_sha256=digest(sub["patch"])))
            contains(r, fields(sub,ids+" snapshot patch_sha256 status") | dict(violations=[]))
            states[state] += 1
            if not demo:
                contains(sub, dict(patch={}))
                eq(r, "proof",False,r["proof"])
            stages = r["chronology"]
            eq(r, "stages", [] if branch == "EMPTY" else ["ingest","ingest","select"],
               [stage["action"] for stage in stages])
            for i, stage in enumerate(stages, 1):
                contains(stage, dict(step=i,violations=[]))
                eq(r, "exit",0,stage["result"]["exit"])
            if stages:
                eq(r,"reopen",stages[1]["result"]["prefix_sha256"],stages[2]["result"]["prefix_sha256"])
                eq(r,"packet",stages[2]["selected_sha256"],r["packet_sha256"])
            trace = r["trace"]
            searches = [s for s in trace if s["action"]=="search"]
            eq(r, "first probe",True,bool(searches))
            eq(r,"trace",["search"] * len(searches) + ["read"] + (["edit","test","submit"] if demo else []),
               [step["action"] for step in trace])
            for i, step in enumerate(trace, 1):
                contains(step, dict(step=i,violations=[]))
            eq(r, "entry",r["visible_sha256"],trace[0]["visible_sha256"])
            eq(r, "probe",trace[0]["action_sha256"],r["first_probe"])
            eq(r, "read",trace[len(searches)]["action_sha256"],r["first_read"])
            eq(r, "response",digest([key(t,"action_sha256 result_sha256") for t in trace]),r["response_sha256"])
            contains(r["cost"], dict(model_calls=0,model_wait_ns=0,
                                    ingest_ns=sum(s["result"]["history_ns"] for s in stages[:2]),
                                    retrieval_ns=sum(s["result"]["history_ns"] for s in stages[2:]),
                                    processes_ns=sum(s["result"]["elapsed_ns"] for s in stages),
                                    tools_ns=sum(t["cost_ns"] for t in trace)))
            costs.update(r["cost"])
        for case, by_arm in branches.items():
            eq(case,"arm coverage", ordinary | ({"FREE_FULL","FREE_SQL"} if demo else set()), set(by_arm))
            comparison = take(pairs,case,case)
            for label,(a,b) in comparisons.items():
                x,y = by_arm[a],by_arm[b]
                eq(comparison,label,dict(same_facts=set(x["facts"])==set(y["facts"]),
                   same_order=x["facts"]==y["facts"], same_body=x["visible_sha256"]==y["visible_sha256"],
                   same_probe=x["first_probe"]==y["first_probe"],same_read=x["first_read"]==y["first_read"],
                   same_response=x["response_sha256"]==y["response_sha256"],
                   same_patch=(x["patch_sha256"]==y["patch_sha256"] if demo else None)), comparison[label])
            eq(comparison,"matched", True, comparison["storage"]["same_body"])
            eq(comparison,"replay", by_arm["SAME_FULL"]["response_sha256"], comparison["replay_sha256"])
        if not demo:
            eq(public_path, "cases", sorted(corpus), sorted(branches))
        for residual in (patches,events,pairs):
            exhausted(residual)
        summary[name] = dict(assignments=len(assignments), projects=len({k[0] for k in branches}), states=states,
                             costs_ns=costs, total_ns=costs["reader_ns"]+costs["processes_ns"],
                             visible_proof=sum(r["proof"] for group in branches.values() for r in group.values()))
    mock = index(lines(mock_path/"negative.jsonl"),ids)
    checked = set()
    duration = 0
    for a in lines(mock_path/"assignments.jsonl"):
        r = take(mock,key(a,ids),a)
        contains(r,a | dict(model=False,visible=False,hidden=None,rejected_duplicate=True,status="submitted"))
        checked.add(key(r,"project case"))
        duration += r["cost_ns"]
    exhausted(mock)
    eq(mock_path,"negative cases",sorted(corpus),sorted(checked))
    summary["negative"] = dict(cases=len(checked), cost_ns=duration)
    summary.update(model_results=None, model_calls=0)
    return summary


def retrieval_score(result, proof, limits):
    rows = result["records"]
    ids = sorted(r["id"] for r in rows)
    valid = len(rows) <= limits[0] and len(encode(rows)) <= limits[1]
    if not proof["solutions"]:
        return result["status"] == "abstain" and not rows and valid
    return (valid and result["status"]=="ok" and len(set(ids))==len(ids)
            and all(proof["records"].get(r["id"]) == r and r["active"] for r in rows)
            and any(ids == sorted(group) for group in proof["solutions"]))


def retrieval(folder):
    cases = index(lines(folder/"cases.jsonl"),"case size transform")
    proofs = index(lines(folder/"proofs.jsonl"),"case visible_hash")
    ids = "project case step arm"
    events = index(lines(folder/"events.jsonl"),ids)
    assignments = index(lines(folder/"assignments.jsonl"),ids)
    profiles = index(lines(folder/"profiles.jsonl"),"project size transform storage mode")
    checks = Counter()
    costs = Counter()
    successes, violations, denominators = Counter(), Counter(), Counter()
    cells, seen = defaultdict(set), set()
    observed = {}
    for k, a in assignments.items():
        r = take(events,k,a)
        contains(r,a)
        p,c,step,arm = k
        size,trans,limit = step.split(":")
        case = cases[c,int(size),trans]
        contains(a,fields(case,"project visible_hash"))
        eq(a,"limits",{2:[2,1024],8:[8,4096],65536:[65536,1073741824]}[int(limit)],a["limits"])
        certified = proofs[c,a["visible_hash"]]
        proof = certified["proof"]
        contains(proof, dict(query=case["query"],events=int(size)))
        seen.add((c,a["visible_hash"]))
        result = r["result"]
        eq(r,"ids",[x["id"] for x in result["records"]],r["ids"])
        eq(r,"bytes",len(encode(result["records"])),r["cost"]["bytes"])
        stable = r["stable"]
        valid = stable and retrieval_score(result, proof, a["limits"])
        checks[arm] += 1
        if limit=="8" and trans=="base":
            observed[p,c,int(size),a["storage"],a["action"]] = result
        if step!="65536:base:8" or case["split"]!="check":
            continue
        m = case["panel"]
        eq(case,"solvable",m=="main",bool(proof["solutions"]))
        eq(case,"fits",m=="main",certified["fits"])
        cells[p,m,arm].add(case["cell"])
        successes[p,m,arm] += int(valid)
        denominators[p,m,arm] += 1
        violations[p,m,arm] += int(not stable or (not valid and result["status"]=="ok"))
        costs[arm] += r["cost"]["elapsed_ns"]
    exhausted(events)
    eq(folder,"proofs",set(proofs),seen)
    projects = sorted({case["project"] for case in cases.values() if case["split"]=="check"})
    eq(folder,"test cases",set(cases),{(a["case"],int(a["step"].split(":")[0]),a["step"].split(":")[1])
                                         for a in assignments.values()})
    for p,m,arm in itertools.product(projects,PANELS,("FULL","EXACT","HYBRID","SQL_SHARED")):
        eq((p,m,arm),"cells",{"scope","chain","rename","independent"},cells[p,m,arm])
        eq((p,m,arm),"balanced",4,denominators[p,m,arm])
    expected_profiles = {(r["project"],r["size"],r["transform"],store,mode) for r in cases.values()
                         for store in ("full","sql") for mode in ("build","restart")
                         if mode=="build" or r["transform"]=="base"}
    eq(folder,"profile coverage",expected_profiles,set(profiles))
    for (p,size,trans,storage,mode),profile in profiles.items():
        contains(profile,dict(rc=0,restored=profile["base_hash"]))
        if mode=="build":
            contains(profile,dict(before=profile["base_hash"],after=profile["base_hash"]))
            for race in profile["races"]:
                eq(profile,"blocked",True,race["blocked"])
                eq(profile,"after",{"records":[],"status":"abstain"},race["after"]["result"])
        else:
            eq(profile,"repeats",2*len(profile["tests"]),len(profile["repeat"]))
            for i, (c,action) in enumerate(profile["tests"]):
                for response in profile["repeat"][2*i:2*i+2]:
                    contains(response,dict(stable=True,result=observed[p,c,size,storage,action]))
    contenders = [a for a in ("EXACT","HYBRID") if not any(violations[p,m,a] for p in projects for m in PANELS)]
    base = min(contenders,key=lambda a: (*(-sum(successes[p,m,a] for p in projects) for m in PANELS),costs[a],a))
    values = {k:v/denominators[k] for k,v in successes.items()}
    rows = paired_rows("V",values,violations,"FULL",base)
    return rows, dict(assignments=len(assignments), base=base, profiles=len(profiles), check_ns=costs, counts=checks,
                      hits={a:[sum(successes[p,m,a] for p in projects) for m in PANELS] for a in checks},
                      violations={a:sum(violations[p,m,a] for p in projects for m in PANELS) for a in checks})


def adviser(folder):
    ids = "split project group pair case repeat arm"
    assignments = index(lines(folder/"assignments.jsonl"),ids)
    events = index(lines(folder/"events.jsonl"),ids)
    times = index(lines(folder/"timings.jsonl"),"assignment")
    queue = index(lines(folder/"queue-input.jsonl"),"case role")
    checks = Counter()
    summary = {}
    winner = None
    local_rules = {"stock","exact","independent","combined"}
    for split in ("dev","check","admit"):
        inputs = index(lines(folder/f"{split}-inputs.jsonl"),"case")
        instruments = index(lines(folder/f"{split}-instruments.jsonl"),"case")
        groups, actions = defaultdict(set), defaultdict(dict)
        arms = sorted(local_rules if split!="admit" else
                      {"rules","mock-astra","mock-decisions"} | {"masked-"+a for a in local_rules})
        raw, headroom = defaultdict(list), []
        for mirror in lines(folder/f"{split}-mirrors.jsonl"):
            p,g,pair = key(mirror,"project group pair")
            groups[p].add(g)
            eq(mirror,"mirrors",2,len(mirror["cases"]))
            useful_sets = []
            for i, c in enumerate(mirror["cases"]):
                item = take(inputs,(c,),mirror)
                refs = take(instruments,(c,),mirror)
                snap, mapping = item["snapshot"], item["mapping"]
                base_cost = {x["id"]:x["cost"] for x in snap["actions"]}
                eq(refs,"catalog",set(base_cost),set(mapping.values()))
                probes = {x["id"]:x["value"] for x in refs["probes"]}
                useful = {a for a,v in probes.items() if v is not None}
                eq(refs,"useful",sorted(useful),sorted(refs["useful"]))
                useful_sets.append(useful)
                headroom.append(int(bool(useful)))
                for ref in refs["probes"]:
                    eq(refs,"probe snapshot",digest(snap),ref["snapshot"])
                for arm in arms:
                    k = split,p,g,pair,c,0,arm
                    a = take(assignments,k,mirror)
                    r = take(events,k,a)
                    masked = arm.startswith("masked-")
                    active = snap | ({"signal":None} if masked else {})
                    visible = mirror["blind"] if masked else mirror["visible"][i]
                    binding = fields(active,"version env") | dict(snapshot=digest(active), available=True,
                              now=0,expires=1,dependencies_ok=True,revoked=False,denied=[])
                    contains(a,dict(mapping_sha256=digest(mapping),snapshot_sha256=digest([active,binding]),
                                    visible_sha256=visible))
                    contains(r,a | dict(step=1,violations=[]))
                    clock = take(times,(digest(a),),r)
                    eq(clock,"elapsed_ns",True,clock["elapsed_ns"]>0)
                    trace = r["log"]
                    facts = []
                    paid = 0
                    seen = set()
                    for j, t in enumerate(trace,1):
                        action = t["action"]
                        eq(r,"new action",False,action in seen or bool(facts))
                        seen.add(action)
                        observation = dict(id=action,snapshot=digest(active),value=probes[action])
                        contains(t,dict(step=j,measurement=observation,cost=base_cost[action],success=action in useful))
                        paid += base_cost[action]
                        if action in useful:
                            facts.append(observation)
                    first = trace[0]["action"]
                    hit = first in useful
                    contains(r,dict(action=first,cost=base_cost[first],facts=facts,predicted=hit,result=hit,
                                    total_cost=paid,completed=bool(facts)))
                    if arm.startswith("mock-"):
                        q = take(queue,(c,arm[5:]),r)
                        contains(a,dict(variants_sha256=digest(q["variants"]),visible_sha256=digest(q["visible"])))
                        contains(q,fields(a,"project mapping_sha256 snapshot_sha256"))
                        ticket = r.get("ticket")
                        reason = "missing"
                        if ticket:
                            contains(ticket["header"], fields(a,"mapping_sha256 snapshot_sha256 visible_sha256 variants_sha256")
                                     | dict(assignment=digest(q),role=arm[5:]))
                            response = ticket["response"]
                            eq(r,"response_sha256",digest(response),ticket["response_sha256"])
                            option = response["choice" if arm=="mock-decisions" else "selected"]
                            if option in (None,"abstain"):
                                reason = "abstain"
                            elif option not in mapping:
                                reason = "unknown_id"
                            else:
                                reason = "accepted" if response["confidence"]>=.6 else "low_confidence"
                        eq(r,"reason",reason,r["reason"])
                        checks[f"{arm}:{reason}"] += 1
                        if reason == "accepted":
                            eq(r,"accepted action",mapping[option],first)
                    actions[c][arm] = (first,r["reason"])
                    raw[arm].append((p,g,pair,c,int(hit),base_cost[first],paid,int(bool(facts))))
                if split=="admit":
                    for arm in ("mock-decisions","mock-astra"):
                        action, why = actions[c][arm]
                        if why != "accepted":
                            eq(c,"fallback",actions[c]["rules"][0],action)
                    eq(c,"winner",winner,a["rule"])
            eq(mirror, "disjoint", useful_sets[0].isdisjoint(useful_sets[1]), mirror["disjoint"])
        exhausted(inputs)
        exhausted(instruments)
        split_data = {}
        for arm, runs in raw.items():
            ratings = {}
            for p, categories in groups.items():
                eq(p,"groups",4,len(categories))
                grouped = []
                for category in categories:
                    votes = [r[4] for r in runs if r[:2]==(p,category)]
                    eq(p,"mirrors per group",2,len(votes))
                    grouped.append(mean(votes))
                ratings[p] = mean(grouped)
            hits,price,paid,done = (sum(r[j] for r in runs) for j in range(4,8))
            split_data[arm] = dict(n=len(runs),projects=ratings,rate=mean(ratings.values()),first_hits=hits,
                                   first_cost=price,total_cost=paid,completed=done)
        summary[split] = split_data
        if split=="check":
            winner = min(local_rules,key=lambda a:(-split_data[a]["rate"],split_data[a]["total_cost"],a))
            eq(folder,"winner",winner,load(folder/"winner.json")["winner"])
        if split=="admit":
            summary["headroom"] = mean(headroom) - split_data["rules"]["rate"]
    for residual in (assignments,events,times,queue):
        exhausted(residual)
    claim = load(folder/"summary.json")
    contains(claim,dict(state="owner_hold",model_calls=0,started=False,violations=0))
    contains(claim["admit"],dict(headroom=summary["headroom"],rules=summary["admit"]["rules"]))
    for split in ("dev","check"):
        eq(folder,split,summary[split],claim[split]["scores"])
    for arm in ("astra","decisions"):
        contains(claim["mock_only"][arm],summary["admit"]["mock-"+arm])
    summary.update(winner=winner,model_results=None,model_calls=0,reasons=checks)
    return summary


def frozen_queue(folder, sources):
    required = {"IV":{"primary","replication"},"VI":{"decisions","astra"}}
    published = load(folder/"manifest.json")
    records, groups = defaultdict(list), defaultdict(dict)
    raw = [list(lines(path)) for path in sources]
    assignments = list(lines(folder/"assignments.jsonl"))
    eq(folder,"count",sum(map(len,raw)),len(assignments))
    contains(published,dict(assignments=len(assignments),authorized=False,external_requests=0,
                            ceiling_usd_all_series=10,state="owner_hold",
                            assignments_sha256=sha(folder/"assignments.jsonl"),
                            sources=[dict(count=len(rows),sha256=sha(path)) for path,rows in zip(sources,raw)]))
    for src, a in zip(itertools.chain(*raw), assignments, strict=True):
        series, role = src["series"],src["role"]
        packet = fields(src,"visible variants")
        filename = f"{series}-{role}.jsonl"
        part = published["parts"][filename]
        derived = {k:v for k,v in src.items() if k not in packet}
        derived.update(profile=part["profile"],registration=published["registration"], packet_sha256=digest(packet),
                       visible_sha256=digest(src["visible"]), variants_sha256=digest(src["variants"]),
                       visible_bytes=len(encode(src["visible"])))
        eq(a,"frozen",derived | fields(published,"frozen_utc owner state") | dict(assignment_id=digest(derived)),a)
        group = key(src,"series project case repeat round") + (src["arm"] if series=="IV" else "",)
        eq(a, "unique role",False,role in groups[group])
        groups[group][role] = key(a,"packet_sha256 snapshot_sha256 mapping_sha256")
        records[filename].append(a)
    for k,members in groups.items():
        eq(k,"pair roles",required[k[0]],set(members))
        eq(k,"shared packet",1,len(set(members.values())))
    totals = {}
    for filename, rows in records.items():
        path = folder/filename
        part = published["parts"][filename]
        eq(path,"sha256",sha(path),part["queue_sha256"])
        eq(path,"part",rows,list(lines(path)))
        tasks = {key(r,"project case arm repeat") for r in rows}
        sizes = sorted(r["visible_bytes"] for r in rows)
        exp = dict(tasks=len(tasks),projects=len({r["project"] for r in rows}),known_rounds_n=len(rows),
                   bytes_total=sum(sizes),invoice_usd=None)
        contains(part["forecast"],exp)
        for label, rank in (("low",10),("typical",50),("high",95)):
            b = sizes[(len(sizes)*rank-1)//100]
            contains(part["forecast"]["scenarios"][label],
                     dict(bytes_per_round=b,bytes_for_n=b*len(sizes),usage_usd=None))
        totals[filename] = exp
    eq(folder,"parts",set(published["parts"]),set(records))
    return dict(pairs=len(groups), assignments=len(assignments), parts=totals, external_requests=0,state="owner_hold")


def verify_public_sessions(root):
    folder, judge = root/"sessions", root/"js_judge"/"paused-273"
    public = root/"corpus"/"public"/"index.json"
    detail = sessions(folder, public, folder/"mock")
    cases = index(load(public)["cases"],"project case")
    mock = index(lines(folder/"mock"/"negative.jsonl"),"project case")
    assignments = index(lines(judge/"assignments.jsonl"),"project case")
    events = index(lines(judge/"events.jsonl"),"project case")
    local = index(lines(folder/"local-only.jsonl"),"project case arm repeat role")
    for e in lines(folder/"events.jsonl"):
        case = cases[key(e,"project case")]
        for role in ("primary","replication"):
            row = take(local,(*key(e,"project case arm repeat"),role),e)
            contains(row,dict(transfer=False,eligible_for_transport=False,state="owner_hold",
                              initial_sha256=e["visible_sha256"],history_sha256=e["packet_sha256"],
                              permissions_sha256=digest(case["permissions"])))
            eq(row,"local_id",digest({k:v for k,v in row.items() if k!="local_id"}),row["local_id"])
    exhausted(local)
    judge_ns = 0
    for k,case in cases.items():
        a = take(assignments,k,case)
        event = take(events,k,case)
        contains(a,dict(patch_sha256=digest({}),arm="baseline",snapshot=case["snapshot"]))
        contains(event,a | dict(action="node",step=1,violations=[]))
        outcome = event["result"]
        contains(outcome,dict(accepted=False,visible_pass=False,tree=a["snapshot"]))
        contains(outcome["measurement"],dict(elapsed_ns=event["cost_ns"],exit=0,stdin_sha256=event["input_sha256"]))
        judge_ns += event["cost_ns"]
        negative = take(mock,k,case)
        path = public.parent / case["case"]
        files = {f.relative_to(path).as_posix():f for f in path.rglob("*") if f.is_file()}
        for f in files.values():
            require_locked(f)
        eq(negative,"snapshot",digest({n:sha(f) for n,f in files.items()}),case["snapshot"])
        name = min(n for n in files if n.endswith(".js"))
        patch = {name:files[name].read_bytes().decode("utf8")+"\n"}
        contains(negative,dict(first_read_sha256=digest(name),patch_sha256=digest(patch)))
    for residual in (mock,assignments,events):
        exhausted(residual)
    contains(load(judge/"summary.json"),dict(model_calls=0,model_score=None,cases=len(cases),ok=True,
             sealed_no_submission=detail["public"]["assignments"],index_sha256=sha(public),
             seal_sha256=sha(folder/"seal.json"),visible_baseline_fail=len(cases)))
    detail.update(judge_ns=judge_ns,judge_acceptances=0,local_only=2*detail["public"]["assignments"])
    return detail


def compare_analysis(expected, result, series):
    pair = [series, series+"_guard"]
    study = result["studies"][series]
    for metric in pair:
        e, r = expected[metric], result["metrics"][metric]
        close(metric,"effect",e["point"],r["effect"])
        close(metric,"minimum",e["minimum"],r["minimum"])
        eq(metric,"projects",e["n"],r["projects"])
        eq(metric,"point goal",e["point"]>=e["minimum"],r["point_reaches_goal"])
        diag = r["diagnostics"]
        for field in ("candidate_mean","reference_mean"):
            close(metric,field,e[field],diag[field])
        eq(metric,"ties",e["ties"],diag["tied_projects"])
        if e["leave_one_out"]:
            loo = list(e["leave_one_out"].values())
            for i,edge in enumerate([min(loo),max(loo)]):
                close(metric,"leave_one_out",edge,diag["leave_one_out"][i])
        if "by_seed" in e:
            for i,seed in enumerate(SEEDS):
                for edge,value in enumerate(e["by_seed"][str(seed)]):
                    close(metric,f"raw_intervals:{seed}:{edge}",value,diag["raw_intervals"][i][edge])
        if e["interval"] is None:
            eq(metric,"interval",None,r["interval"])
        else:
            eq(metric,"interval present",True,r["interval"] is not None)
            for edge,value in enumerate(e["interval"]):
                close(metric,f"interval:{edge}",value,r["interval"][edge])
    passed = all(expected[m]["reaches"] is True for m in pair)
    eq(series,"both_lower_pass",passed,study["both_lower_pass"])
    eq(series,"decision","pilot_only",study["status"])
    return dict(both_lower_pass=passed,status="pilot_only")


def verify_families(rows, families, series):
    relevant = [f for f in families if f["series"]==series]
    projects = sorted({r["project"] for r in rows})
    matched = [f for f in relevant if f["split"]=="check" and f["project"] in projects]
    eq(series,"check families",projects,sorted(f["project"] for f in matched))
    for field in ("project","group","structure_sha256","content_sha256"):
        counts = Counter(f[field] for f in relevant)
        for f in matched:
            eq(f,field,1,counts[f[field]])


def replay_study(series):
    if series=="I":
        folder = ROLES/"provenance"
        _, dev = provenance(folder/"dev")
        rows, check = provenance(folder/"check")
        return folder, rows, dict(dev=dev,check=check)
    if series=="II":
        folder = ROLES/"performance"
        trial = folder/"check273"
        eq(trial,"design",load(folder/"check-design.json")["check_assignments"],sha(trial/"assignments.jsonl"))
        rows, check = performance(trial)
        return folder, rows, dict(check=check)
    if series=="III":
        folder = ROLES/"migrations"
        rows, detail = migrations(folder)
    else:
        folder = ROLES/"retrieval"
        rows, detail = retrieval(folder)
    return folder, rows, detail


def verify_snapshot(expected):
    for name,value in sorted(expected.items()):
        rel = PurePosixPath(name)
        path = A / rel
        if rel.is_absolute() or ".." in rel.parts or "\\" in name or ":" in name or name!=rel.as_posix():
            raise Disagreement(name,"path","relative",name)
        if not path.resolve().is_relative_to(A):
            raise Disagreement(name,"path","inside snapshot",name)
        eq(path,"sha256",value,sha(path))


def write_new(path, value):
    with path.open("xb") as f:
        f.write(encode(value)+b"\n")
    eq(path,"output bytes",encode(value)+b"\n",path.read_bytes())


def audit():
    snapshot = A/"snapshot.json"
    frozen = load(snapshot)
    INPUTS.update(frozen["files"])
    verify_snapshot(INPUTS)
    registration = load(A/"registration.json")
    registered = 0
    for path, sha256 in registration["files"].items():
        if path.startswith("artifacts/continuum3-v6/"):
            rel = path.removeprefix("artifacts/continuum3-v6/")
            eq(rel,"registration",sha256,INPUTS.get(rel))
            registered += 1
    summary = dict(snapshot_sha256=sha(snapshot),registration_sha256=sha(A/"registration.json"),
                   files=len(INPUTS),registered_inside_snapshot=registered,script_sha256=sha(Path(__file__)),
                   numpy=np.__version__,python=sys.version.split()[0],scope="offline_pilots_only",
                   first_incompatible=None,series={},metrics={},grants_acceptance=False)
    projects = []
    families = list(lines(ROLES/"stats"/"families.jsonl"))
    comparisons = {}
    for series in ("I","II","III","IV","V","VI","queue"):
        if series=="IV":
            detail = verify_public_sessions(ROLES)
        elif series=="VI":
            detail = adviser(ROLES/"adviser")
        elif series=="queue":
            detail = frozen_queue(A/"queue",[ROLES/r/"queue-input.jsonl" for r in ("sessions","adviser")])
        else:
            folder, rows, detail = replay_study(series)
            if rows:
                if series!="II":
                    verify_families(rows,families,series)
                calculations = estimates(series,rows)
                compare_export(folder,series,rows)
                projects.extend(rows)
                summary["metrics"].update(calculations)
                comparisons[series] = calculations
        summary["series"][series] = detail
    # Итоговые оценки авторов загружаются после собственной свёртки.
    source = A/"analysis"/"analysis.json"
    owner = load(source)
    contains(owner,dict(family_size=12,tail=1/480,seeds=list(SEEDS),one_based_ranks=[417,199584],
                        replicates_per_seed=REPS,rows=len(projects),grants_acceptance=False))
    eq(source,"metrics",set(summary["metrics"]),set(owner["metrics"]))
    for s, metrics in comparisons.items():
        summary["series"][s]["decision"] = compare_analysis(metrics,owner,s)
    for s in ("IV","VI"):
        eq(source,s,"owner_hold",owner["studies"][s]["status"])
    verify_snapshot(INPUTS)
    eq(snapshot,"sha256",summary["snapshot_sha256"],sha(snapshot))
    return summary, projects


def write_rows(export, rows):
    # Независимая проверка полноты непосредственно перед записью результата.
    for r in rows:
        for field in ("a", "b"):
            value = r.get(field)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise Disagreement(r, field, "finite number", value)
    with export.open("xb") as f:
        for r in rows:
            f.write(encode(r)+b"\n")
    eq(export,"output records",rows,list(lines(export)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        out.mkdir(parents=True,exist_ok=False)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        report, rows = audit()
        INPUTS.clear()
        export = out/"rows.jsonl"
        write_rows(export, rows)
    except (OSError,ValueError,TypeError,KeyError,IndexError,ZeroDivisionError) as exc:
        issue = exc.details if isinstance(exc,Disagreement) else dict(error=type(exc).__name__,reason=str(exc))
        failure = dict(status="incompatible",grants_acceptance=False,first_incompatible=issue)
        write_new(out/"report.json",failure)
        print(encode(failure).decode(),file=sys.stderr)
        return 1
    finally:
        INPUTS.clear()
    report.update(status="matched",rows=len(rows),rows_sha256=sha(export))
    write_new(out/"report.json",report)
    print(encode(fields(report,"status rows rows_sha256 snapshot_sha256 first_incompatible")).decode())
    return 0


if __name__=="__main__":
    raise SystemExit(main())
