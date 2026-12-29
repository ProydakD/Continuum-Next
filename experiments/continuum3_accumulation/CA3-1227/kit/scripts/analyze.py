"""Descriptive recount of a sealed log. Does not grant release approval."""
import argparse
from collections import defaultdict, Counter
import json
from pathlib import Path
from statistics import mean
from study import K, ARMS, CONDITIONS, STRATA, EMPTY, MODEL, check, digest, hashed, lines, read_plan

MONEY = "cost_microusd"
OPTIONAL = (MONEY, "memory_microusd", "input_tokens", "cached_input", "output_tokens",
            "repeat_errors", "reinvestigations", "stale")
FIELDS = ("id", "stage", "session", "snapshot", "task", "judge", "before", "after",
          "model", "effort", "confirmed", "receipt", "started_ms", "ended_ms",
          "status", "success", "critical", "missing_reason") + OPTIONAL


def validate(d, plan, rows):
    data, sessions, receipts = {}, set(), set()
    for r in rows:
        check(set(r) == set(FIELDS), "required result fields: " + repr(sorted(set(FIELDS)^set(r))))
        check(r["id"] not in data, "duplicate assignment")
        check(isinstance(r["session"],str) and r["session"].strip() and r["session"] not in sessions,
              "reused or empty session")
        check(hashed(r["receipt"]) and r["receipt"] not in receipts, "duplicate/missing receipt")
        sessions.add(r["session"])
        receipts.add(r["receipt"])
        data[r["id"]] = r
    check(len(data) == len(plan) and set(data) == {p["id"] for p in plan}, "lost or extra assignment")
    current, barrier, latest = {}, defaultdict(int), defaultdict(int)
    completed = {}
    for p in plan:
        r = data[p["id"]]
        family = p["project"]
        check(all(p[k] == r[k] for k in ("task","snapshot","judge")), "different inputs")
        check(r["stage"] == d["stage"] and r["model"] == MODEL and r["effort"] == "xhigh",
              "stage or requested model mismatch")
        check(r["confirmed"] is True or r["confirmed"] is None, "model conflict")
        check(d["stage"] != "synthetic" or r["confirmed"] is None, "simulated receipt")
        for key in ("started_ms","ended_ms","success","critical"):
            check(type(r[key]) is int and r[key] >= 0, "bad integer " + key)
        for key in OPTIONAL:
            check(r[key] is None or (type(r[key]) is int and r[key] >= 0), "invalid " + key)
        check(r["success"] <= 1 and r["critical"] <= 1 and not (r["critical"] and r["success"]),
              "critical success or bad flag")
        check(r["status"] in ("judged","refused","timeout","infra","lost","invalid"), "unknown status")
        check(not r["success"] or r["status"] == "judged", "unjudged success")
        check(not any(r[k] is None for k in OPTIONAL) or
              (isinstance(r["missing_reason"],str) and r["missing_reason"].strip()), "unexplained null")
        for part, whole in (("cached_input","input_tokens"),("memory_microusd",MONEY)):
            check(r[part] is None or (r[whole] is not None and r[part] <= r[whole]),"invalid subcount")
        if current.get(family) != p["wave"]:
            current[family] = p["wave"]
            barrier[family] = latest[family]
        check(barrier[family] <= r["started_ms"] < r["ended_ms"], "wave order/time")
        latest[family] = max(latest[family],r["ended_ms"])
        previous = completed[p["parent"]] if p["parent"] is not None else EMPTY
        check(hashed(r["after"]) and r["before"] == previous, "foreign or broken memory chain")
        if p["slot"] or p["arm"] == "A":
            check(r["after"] == r["before"], "write in probe or A")
        completed[p["id"]] = r["after"]
        yield dict(**p, result=r)


def total(rows, key):
    vals = [x["result"][key] for x in rows]
    return None if None in vals else sum(vals)


def stats(rows):
    n = len(rows)
    check(n > 0, "empty group")
    result = {k:total(rows,k) for k in ("success","critical",*OPTIONAL)}
    result["n"] = n
    result["status"] = dict(Counter(x["result"]["status"] for x in rows))
    result["wall_ms"] = sum(x["result"]["ended_ms"]-x["result"]["started_ms"] for x in rows)
    result["success_rate"] = result["success"]/n
    for k in (MONEY,"wall_ms","input_tokens","output_tokens"):
        result[k+"_per_success"] = (result[k]/result["success"] if result[k] is not None
                                    and result["success"] else None)
    return result


def compare(left,right):
    check([(x["project"],x["task"]) for x in left] ==
          [(x["project"],x["task"]) for x in right],"unpaired comparison")
    a,b = stats(left),stats(right)
    delta = [x["result"]["success"]-y["result"]["success"] for x,y in zip(left,right)]
    u,v = (t[MONEY+"_per_success"] for t in (a,b))
    return dict(pairs=len(delta),wins=delta.count(1),losses=delta.count(-1),ties=delta.count(0),
                delta_pp=100*sum(delta)/len(delta),saving_pct=100*(1-u/v) if u is not None and v else None)


def payback(left,right):
    cost = wins = stale = 0
    first = start = None
    for i,(l,r) in enumerate(zip(left,right,strict=True),1):
        a,b = l["result"],r["result"]
        if any(row[key] is None for row in (a,b) for key in (MONEY,"stale")):
            return dict(first=None,sustained=None,known=False)
        cost += a[MONEY]-b[MONEY]
        wins += a["success"]-b["success"]
        stale += a["stale"]-b["stale"]
        if cost < 0 and wins >= 0 and stale <= 0:
            first = first or i
            start = start or i
        else:
            start = None
    return dict(first=first,sustained=start,known=True)


def summary(vector):
    n=len(vector)
    if None in vector:
        return dict(n=n,mean=None,loo=None,positive=None)
    return dict(n=n,mean=mean(vector),positive=sum(v>0 for v in vector),
                loo=[mean(vector[:i]+vector[i+1:]) for i in range(n)] if n>1 else [])


def analyze(d,plan,rows):
    data = list(validate(d,plan,rows))
    groups = defaultdict(list)
    for x in data:
        groups[x["project"], x["role"], x["arm"]].append(x)
    families = {}
    for f in d["projects"]:
        main = {a:groups[f,"main",a] for a in ARMS}
        probes = {a:groups[f,"probe",a] for a in CONDITIONS}
        record = families[f] = dict(prefix={},block={},probe={},by_stratum={},comparisons={},
            payback={a:payback(main["D"],main[a]) for a in ARMS[:-1]},
            diagnostic_rebuild=stats(groups[f,"rebuild","D10"]))
        last = 0
        for k in K:
            record["prefix"][k]={a:stats(v[:k]) for a,v in main.items()}
            record["block"][k]={a:stats(v[last:k]) for a,v in main.items()}
            sub = {a:[x for x in v if x["step"] == k] for a,v in probes.items()}
            record["probe"][k]={a:stats(v) for a,v in sub.items()}
            record["by_stratum"][k]={s:{a:sum(x["result"]["success"] for x in v
                if x["stratum"]==s) for a,v in sub.items()} for s in STRATA}
            record["comparisons"][k]=dict(
                prefix={a:compare(main["D"][:k],main[a][:k]) for a in ARMS[:-1]},
                probe={a:compare(sub["D"],sub[a]) for a in CONDITIONS if a!="D"})
            last = k
        record["early_late_pp"] = {a:compare(main["D"][-50:],main[a][-50:])["delta_pp"]-
            compare(main["D"][:50],main[a][:50])["delta_pp"] for a in ARMS[:-1]}
    contrasts = {}
    for k in K:
        contrasts[k]={}
        for mode in ("prefix","probe"):
            sample = next(iter(families.values()))["comparisons"][k][mode]
            contrasts[k][mode] = {a:{m:summary([r["comparisons"][k][mode][a][m]
                for r in families.values()]) for m in ("delta_pp","saving_pct")} for a in sample}
    growth = [r["comparisons"][200]["probe"]["D10"]["delta_pp"]-
              r["comparisons"][50]["probe"]["D10"]["delta_pp"] for r in families.values()]
    flags = []
    if d["stage"]!="field": flags.append("NOT_FIELD_DATA")
    if any(r["confirmed"] is None for r in rows): flags.append("MODEL_NOT_VERIFIED")
    if any(r["status"] in ("lost","infra","invalid") for r in rows): flags.append("CHECK_MISSING_OR_INVALID")
    if any(r["critical"] for r in rows): flags.append("CRITICAL_REVIEW_REQUIRED")
    if any(r[MONEY] is None for r in rows): flags.append("INCOMPLETE_COST")
    if any(r["stale"] is None for r in rows): flags.append("INCOMPLETE_STALENESS")
    return dict(stage=d["stage"],design_hash=digest(d),assignments=len(rows),
                descriptive_only=True,flags=flags,family_order=d["projects"],
                nulls={k:sum(r[k] is None for r in rows) for k in OPTIONAL},
                main=stats([x for x in data if x["role"]=="main"]),
                diagnostics=stats([x for x in data if x["role"]!="main"]),
                aggregate=contrasts,history_growth_200_minus_50_pp=summary(growth),families=families)


def main():
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("directory",type=Path)
    opt=arg.parse_args()
    d,plan = read_plan(opt.directory)
    print(json.dumps(analyze(d,plan,lines(opt.directory/"results.jsonl")),indent=2,allow_nan=False))


if __name__=="__main__":
    main()
