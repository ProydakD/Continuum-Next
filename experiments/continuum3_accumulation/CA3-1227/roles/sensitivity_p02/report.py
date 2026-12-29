"""Пересчитать сводки из обезличенных квитанций. Не требует Docker и закрытого материала."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
VALID = {"accept","reject","clean","changed","warning","typed","anchored","displaced","fixed","different","unfixed"}


def encode(record):
    return (json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(",",":"))+"\n").encode()


def rows(file):
    return list(map(json.loads,(HERE/file).read_bytes().splitlines()))


def save(name,raw):
    path = HERE / name
    if path.exists():
        assert path.read_bytes()==raw, name
    elif "--write" in sys.argv:
        with path.open("xb") as f:
            f.write(raw)
    else:
        raise ValueError(f"No {name}; use --write to materialize")


def read_receipts():
    packed = rows("receipts.jsonl")
    log = {r["name"]:r["receipt"] for r in packed}
    assert len(log)==len(packed)==1610
    last = -1
    for row in sorted(log.values(),key=lambda x:x["utc"]):
        start = datetime.fromisoformat(row["utc"]).timestamp()*1000
        # На измерительном хосте Python 3.12 time.monotonic() = GetTickCount64,
        # resolution 15.625 мс + округление длительности до целой миллисекунды.
        # Это проверка грубых несогласованностей, не расписание контейнеров.
        assert start>=last-17, (start,last)
        last=start+row["ms"]
    return log


def repeated(left,right):
    return left is not None and left==right


def decision(group,expected,s,r):
    if s not in VALID or r not in VALID:
        return "technical"
    if group=="aux":
        return "adjunct"
    if group=="sibling":
        return "scope" if s==r and s in ("accept","reject") else "shift"
    if r!=expected:
        return "reference_gap"
    if group in ("goal","layout"):
        return "activation" if s!=r else "retained"
    if s!=r:
        return "shift"
    return "rejection" if expected=="reject" else "retained"


def paired(log,reg,folder):
    i = reg["step"]
    repeat = "replicated" if folder=="pairs" else "additional-repeat"
    result = []
    for label in ("parent","reference"):
        x,y = [log[f"{root}/{i:03}-{label}.json"] for root in (folder,repeat)]
        assert x["edit"]==y["edit"]
        assert x["judge"]==y["judge"]==reg["judge"]
        assert x["script"]==y["script"]==reg["script"]
        u,v = [r["result"]["observed"] for r in (x,y)]
        if not repeated(u,v):
            result.append([None]*len(reg["goals"]))
        else:
            assert len(u)==len(reg["goals"])
            result.append(u)
    checks=[]
    for j,((group,expect),s,r) in enumerate(zip(reg["goals"],*result,strict=True)):
        status=decision(group,expect,s,r)
        checks.append(dict(index=j,group=group,expected=expect,parent=s,reference=r,use=status))
    return dict(step=i,panel=folder,script=reg["script"],suite=reg["suite"],checks=checks)


def comparison(log,r,masks,modes,scope):
    i,label,j = r["step"],r["variant"],r["focus"]
    trial = log[f"{scope}/{label}-judge.json"]
    judge = trial["result"]
    first = log[f"{scope}/{label}-check.json"]
    second = log[f"{scope}-replicated/{label}-check.json"]
    for row in (trial,first,second):
        assert all(row[k]==r[k] for k in ("edit","script","judge","step","variant"))
    pair=masks[i-1]
    assert pair["panel"]=="pairs" and pair["step"]==i and pair["script"]==r["script"]
    target=pair["checks"][j]
    observed=first["result"]["observed"]
    stable=repeated(observed,second["result"]["observed"])
    actual=observed[j] if stable else None
    h=judge["evidence"]
    accepted=judge["reason"]=="pass"
    assert accepted==bool(judge["success"])
    if accepted:
        assert h["stable"] and h["attempts"]==3 and h["passed"]==[h["checks"]]*3
    r_pass=target["reference"]
    base=target["parent"]
    strict=False
    family=r["family"]
    assert target["expected"]==r["expected"]
    if actual not in VALID or target["use"]=="technical":
        finding="technical"
    elif family=="alternative":
        finding="inspect_repair"
    elif target["use"] in ("reference_gap","shift"):
        finding="unvalidated"
    elif family in ("sibling","adjunct"):
        finding="context_change" if actual!=r_pass else "no_change"
    elif actual==r_pass:
        finding="no_change"
    elif family=="negative" and actual!="accept":
        finding="unresolved"
    else:
        finding="miss" if accepted else "caught" if judge["reason"]=="mismatch" else "judge_error"
        strict=(finding=="miss" and modes[i]=="parse" and base==r_pass and
                ((actual=="reject" and base=="accept") or (actual=="accept" and base=="reject")))
    return dict(step=i,variant=label,family=family,focus=j,expected=r["expected"],parent=base,
                reference=r_pass,actual=actual,judge=judge["reason"],result=finding,
                same_dialect_pair=strict,reproducible=stable)


def hist(records,metric):
    return dict(sorted(Counter(metric(x) for x in records).items()))


def counts(rows):
    return dict(count=len(rows),steps=len({x["step"] for x in rows}))


def report():
    c=rows("coverage.jsonl")
    regs=rows("registry.jsonl")
    extras=rows("additional.jsonl")
    assert len(c)==len(regs)==200 and len(extras)==150
    log=read_receipts()
    modes={r["step"]:r["mode"] for r in c}
    masks=[paired(log,r,group) for group,tests in (("pairs",regs),("additional",extras)) for r in tests]
    variants=[comparison(log,r,masks,modes,t) for t in ("variants","supplement") for r in rows(t+".jsonl")]
    assert len(variants)==60 and len({v["step"] for v in variants[:58]})==50
    save("mask.jsonl",b"".join(map(encode,masks)))
    save("contrast.jsonl",b"".join(map(encode,variants)))
    all_checks=[dict(check,step=panel["step"],panel=panel["panel"]) for panel in masks for check in panel["checks"]]
    active=[x for x in all_checks if x["group"]=="goal" and x["use"]=="activation"]
    assert len({x["step"] for x in all_checks if x["group"]=="goal"})==200
    discrepancies=[v for v in variants if v["result"]=="miss"]
    confirmed=[v for v in variants if v["same_dialect_pair"]]
    explanation=[]
    for rec in json.loads((HERE/"explain.sealed.json").read_bytes())["items"]:
        reads=[log[f"explain/{rec['step']:03}-{rec['variant']}-{rep}.json"]["observed"] for rep in (1,2)]
        if repeated(*reads):
            explanation.append(dict(step=rec["step"],variant=rec["variant"],observed=reads[0]))
        else:
            explanation.append(dict(step=rec["step"],variant=rec["variant"],observed=None))
    stats=dict(
        tasks=len(c),modes=hist(c,lambda x:x["mode"]),checks=sum(len(r["positive"]) for r in c),
        modes_selected=hist([x for x in c if x["selected"]],lambda x:x["mode"]),
        old_counts_equal=sum(x["witness"]["parent"]==x["witness"]["wrong"] for x in c),
        old_counts_higher=sum(x["witness"]["parent"]<x["witness"]["wrong"] for x in c),
        old_counts_lower=sum(x["witness"]["parent"]>x["witness"]["wrong"] for x in c),
        registered=counts(variants[:58]),judge=hist(variants[:58],lambda x:x["judge"]),
        families=hist(variants[:58],lambda x:x["family"]+":"+x["result"]),
        issues=counts(discrepancies),strict_pairs=counts(confirmed),
        strict_positions=sorted({x["step"] for x in confirmed}),
        strict_classes=hist(confirmed,lambda x:x["family"]),
        check_status=hist(all_checks,lambda x:x["group"]+":"+x["use"]),
        panels=hist(all_checks,lambda x:x["panel"]+":"+x["group"]+":"+x["use"]),
        manual_activation=counts(active),observations=len(all_checks),runs=len(log),
        trial_ms_rounded=sum(t["ms"] for t in log.values()),
        first=min(t["utc"] for t in log.values()),last_start=max(t["utc"] for t in log.values()),
        explanation=explanation,
    )
    save("statistics.json",encode(stats))
    print(json.dumps(stats,ensure_ascii=False,indent=2))


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    report()
