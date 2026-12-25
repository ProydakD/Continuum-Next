"""Статистика V1. Фиксируется ДО чтения result.json и итоговых оценок."""
from collections import Counter
import math
import numpy as np

from base import read, save, OUT, F, R, SIZE, file_sha

CONFIG = read(F/"prereg.json")
PLAN = CONFIG["inference"]


def mcnemar(a,b):
    return min(1.0, sum(math.comb(a+b,i) for i in range(min(a,b)+1))*2/(2**(a+b)))


def estimate(name,rows):
    rule = CONFIG["endpoints"][name]
    arm, ref, statistic = rule["arm"],rule["baseline"],rule["statistic"]
    n, units = rule["n"],rule["units"]
    assert n==len(rows)
    def series(branch, field):
        return np.array([a[branch][field] for a in rows])

    def matrix(branch):
        if statistic=="saving":
            return -series(branch,"cost")
        if statistic=="binary":
            return series(branch,"solved")
        if statistic=="quality":
            return series(branch,"solved")/series(branch,"eligible")
        return series(branch,statistic)
    x,y = matrix(arm),matrix(ref)
    diff = x-y
    win,loss = int((diff>0).sum()),int((diff<0).sum())
    ties = n-win-loss
    # Методика задаёт seed без общей последовательности: одинаковый запуск
    # генератора для каждого критерия сохраняет пары между связанными оценками.
    rng = np.random.default_rng(PLAN["seed"])
    samples = rng.integers(0,units,(PLAN["draws"],units))
    if statistic=="saving":
        point = 1-x.sum()/y.sum()
        bootstrap = 1-x[samples].sum(axis=1)/y[samples].sum(axis=1)
    elif statistic=="quality":
        def quality(branch):
            a,b = series(branch,"solved"),series(branch,"eligible")
            return a.sum()/b.sum(), a[samples].sum(axis=1)/b[samples].sum(axis=1)
        p,s = quality(arm)
        q,t = quality(ref)
        point,bootstrap = p-q,s-t
    else:
        point = diff.mean()
        bootstrap = diff.reshape(units,-1).mean(axis=1)[samples].mean(axis=1)
    result = dict(arm=arm,control=ref,n=n,units=units,estimate=float(point),wins=win,losses=loss,
                  ties=ties,threshold=rule["minimum"],strict=rule["strict"])
    if statistic=="binary":
        result.update(mcnemar=mcnemar(win,loss),joint_success=int((x*y).sum()))
    for field,correction in (("ci95",1),("simultaneous",PLAN["gates"])):
        tail = PLAN["alpha"]/(2*correction)
        ci = np.quantile(bootstrap,[tail,1-tail],method="linear").tolist()
        if statistic=="binary" and win==loss==0:
            limit = 1-tail**(1/units)
            result[field+"_raw"] = ci
            ci = [-limit,limit]
        result[field] = ci
    lo,hi = result["simultaneous"]
    threshold = rule["minimum"]
    passed = lo>threshold if rule["strict"] else lo>=threshold
    result["gate"] = "pass" if passed else ("fail" if hi<threshold else "open")
    if name=="II":
        result["gate"] = "incomplete"
        result["complete_pairs"] = sum(r[arm]["missing"]==r[ref]["missing"]==0 for r in rows)
        result["identified"] = [sum(r[arm]["solved"]-r[ref]["optimistic"] for r in rows)/n,
                                sum(r[arm]["optimistic"]-r[ref]["solved"] for r in rows)/n]
    return result


def summarize(rows,branch):
    entries = [r[branch] for r in rows]
    totals = {k:sum(r[k] for r in entries) for k,v in entries[0].items() if isinstance(v,int)}
    for k in ("changed","stable"):
        if k in entries[0]:
            totals[k]=sum(r[k] for r in entries)/len(entries)
    if "cells" in entries[0]:
        totals["cells"]={c:dict(solved=sum(r["cells"][c]["solved"] for r in entries),
                                 eligible=sum(r["cells"][c]["eligible"] for r in entries),
                                 mean=np.mean([r["cells"][c]["solved"]/r["cells"][c]["eligible"] for r in entries]))
                         for c in entries[0]["cells"]}
    return totals


def calculate():
    assert PLAN["seed"]==27705411 and PLAN["gates"]==8 and PLAN["draws"]==10000
    series = {d:read(R/(d+".json")) for d in SIZE}
    endpoints = {k:estimate(k,series[rule["direction"]]) for k,rule in CONFIG["endpoints"].items()}
    summaries = {d:{a:summarize(rows,a) for a in rows[0] if a!="group"} for d,rows in series.items()}
    pilot = read(R/"pilot-check.json")
    assert pilot["actual"]["incomplete"]>0
    assert all(summaries["II"][arm]["missing"]==data["missing"] for arm,data in pilot["arms"].items())
    assert summaries["III"]["FULL"]["errors"]<=summaries["III"]["GUARD"]["errors"]
    assert summaries["IV"]["ADAPT"]["errors"]==0
    verdicts = {}
    for d in SIZE:
        gates = [ep["gate"] for k,ep in endpoints.items() if k.split("-")[0]==d]
        if "fail" in gates:
            verdicts[d]="опровергнуто в проверенных условиях"
        elif all(g=="pass" for g in gates):
            verdicts[d]="поддержано в проверенных условиях"
        else:
            verdicts[d]="данных недостаточно"
    split = {}
    for label in ("A","B"):
        sub = [v for v in series["II"] if v["group"]==label]
        split[label]={a:summarize(sub,a) for a in ("FULL","TXT","ONE")}
        wx = sum(v["FULL"]["solved"]>v["TXT"]["solved"] for v in sub)
        lx = sum(v["FULL"]["solved"]<v["TXT"]["solved"] for v in sub)
        split[label]["pairs"] = [wx,lx,len(sub)-wx-lx]
    files = [R/(d+".json") for d in SIZE]+[R/(k+".json") for k in (
        "pins","rules-check","pilot-check","trajectory-check","cross-check","chain-check")]
    scripts = ["base","pins","rules","reader","traces","adapt","cross","chain","estimate"]
    files += [OUT/(k+".py") for k in scripts]
    return dict(pins=read(R/"pins.json"),gate_verdicts=verdicts,endpoints=endpoints,counts=summaries,groups=split,
                pilot=pilot, diagnostic_I=read(R/"rules-check.json"),diagnostic_III=read(R/"trajectory-check.json"),
                diagnostic_V=read(R/"cross-check.json"),journey=read(R/"chain-check.json"),
                seed=PLAN["seed"],draws=PLAN["draws"],numpy=np.__version__,sha256={p.name:file_sha(p) for p in files})


if __name__=="__main__":
    result = calculate()
    path = OUT/"blind.json"
    if path.exists():
        assert read(path)==result
    else:
        save(path,result)
    print(result["gate_verdicts"])
    for k,v in result["endpoints"].items():
        print(k,v)
