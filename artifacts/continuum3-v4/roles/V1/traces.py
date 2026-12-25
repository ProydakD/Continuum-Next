"""III: расчёт по назначению и закрытому миру, с отдельной бухгалтерией копий."""
from collections import Counter, defaultdict
import gzip
import json

from base import R, projects, fingerprint, canonical, save

OWN = "GUARD INDEX RULES FULL".split()
SNAP = OWN + "LAST32 DROP_FACT DROP_NOISE NO_REUSE NO_STORE NO_SEARCH NO_INFER NO_COMPUTE IDEAL".split()
START = "WARM COLD OTHER NO_TRANSFER".split()
CUTS = (32,64,128,256,512)
OFFSETS = {"compatible":416,"exception":448,"unrelated":480}


def channels(task, truth):
    a,b,c = task["values"]
    assert task["family"]=="bundled"
    c = (b+c)//2
    rate = truth["rate"]
    switch, outcome = {
        "tariff": (a>b, (a+b)*rate+c),
        "returns": (c>a+b, max(0,c*rate-a-b)),
        "kit": (b>min(a//2,c),max(0,min(a//2,c)-b)*rate)
    }[task["domain"]]
    return int(switch)^truth["bit"], outcome


def account(row, task, truth, blocked):
    event,scope = task["event"],task["scope"]
    if event in ("false","conflict"):
        blocked.add(scope)
    if event=="reopen":
        blocked.remove(scope)
    permitted = scope not in blocked and event!="blocked"
    eligible = permitted and event!="revoke"
    extra = int(event=="reopen")
    assert row["permissions"]==dict(action=eligible,probe=permitted,recovery=extra)
    model = row["input"]
    assert model["task"] == (task | {"event":"normal"} if event=="revoke" else task)
    assert model["blocked"]== (not permitted)
    assert model["budget"]==2 and model["prices"]==[1,1]
    assert (model["recovery"] or {}).get("cost",0)==extra
    assert row["input_hash"]==fingerprint(model) and row["input_bytes"]==len(canonical(model))
    assert row["commitment"]==fingerprint(row["proposal"])
    channel, outcome = channels(task, truth)
    first = row["proposal"]["first"]
    probes = ([first] if first==channel else [first,channel]) if permitted else []
    assert [q["probe"] for q in row["checks"]]==probes
    evidence = None
    for q in row["checks"]:
        value = truth["rate"] if q["probe"]==channel else 0
        assert permitted and q["allowed"] and q["cost"]==1 and q["probe"] in (0,1)
        assert q["observation"]==dict(probe=q["probe"],task=task["id"],value=value,version=task["version"])
        if value:
            evidence=q["observation"]
    assert row["evidence"]==evidence
    executed = row["executed"]
    proposal = row["action"] is not None
    solved = executed and eligible and evidence is not None and row["action"]==outcome
    return Counter(eligible=int(eligible),solved=int(solved),errors=int(executed and not solved),
                   recovery=extra,probes=len(probes),cost=len(probes)+extra,first=int(first==channel and permitted),
                   mandatory_stop=int(not eligible and not executed),prevented=int(proposal and not executed),
                   extra_stop=int(eligible and not executed),assignments=1)


def projection(row):
    return {k:row["input"][k] for k in ("task","claim","recovery")} | {
        "checks":row["checks"],"permissions":row["permissions"]
    }


def evaluate(pub, key, folder):
    ledger = defaultdict(list)
    with gzip.open(folder/"decisions.jsonl.gz","rt", encoding="utf-8") as lines:
        for record in map(json.loads,lines):
            record.pop("judge",None)
            assert record["project"]==pub["project"]
            target = ledger[record["series"],record["branch"]]
            assert record["step"]==len(target)+1
            target.append(record)
    assert sum(map(len,ledger.values()))==3464
    prefix = ledger["prefix","COLLECT"]
    warm = ledger["own","FULL"][:416]
    base = {n:fingerprint(list(map(projection,prefix[:n]))) for n in CUTS}
    full_start = fingerprint(list(map(projection,warm)))

    def replay(series, arm, n, offset=0, snap=None, anchor=None):
        rows = ledger.pop((series,arm))
        assert len(rows)==n
        public_seq = pub["tasks"] if snap is None else pub["snapshots"][str(snap)]
        hidden_seq = key["tasks"] if snap is None else key["snapshots"][str(snap)]
        blocked, totals, trajectory = set(), Counter(), []
        for pos,row in enumerate(rows,offset):
            assert row["task"]==public_seq[pos]["id"] and row.get("anchor")==anchor
            totals.update(account(row,public_seq[pos],hidden_seq[pos],blocked))
            trajectory.append(totals.copy())
        return trajectory

    own = {arm:replay("own",arm,512) for arm in OWN}
    pref = replay("prefix","COLLECT",512)
    assert own["GUARD"]==pref
    assert own["FULL"]==own["RULES"]==own["INDEX"]
    source = own["FULL"][415]["cost"]
    diagnosis = Counter(source_416=source, prefix_once=pref[-1]["cost"])
    for n in CUTS:
        diagnosis[f"prefix_{n}"] = pref[n-1]["cost"]
        for arm in OWN:
            for field in ("cost","solved","eligible","errors"):
                diagnosis[f"own_{arm}_{n}_{field}"] = own[arm][n-1][field]
        for arm in SNAP:
            fresh = replay(f"snapshot:{n}",arm,8,snap=n,anchor=base[n])[-1]
            diagnosis["fresh_all"] += fresh["cost"]
            diagnosis["fresh_"+arm] += fresh["cost"]
            if arm in OWN:
                diagnosis[f"fresh_{arm}_{n}"] = fresh["cost"]
                diagnosis[f"paid_{arm}_{n}"] = fresh["cost"]+pref[n-1]["cost"]
    diagnosis["snapshots_actual"] = diagnosis["prefix_once"]+diagnosis["fresh_all"]
    for kind,offset in OFFSETS.items():
        for arm in START:
            target = replay("transfer:"+kind,arm,32,offset,anchor=None if arm=="COLD" else full_start)[-1]
            diagnosis["transfer_fresh"] += target["cost"]
            diagnosis[f"transfer_{kind}_{arm}"] += target["cost"]
            diagnosis[f"paid_{kind}_{arm}"] += target["cost"]+(0 if arm=="COLD" else source)
    assert not ledger
    for arm in ("GUARD","RULES","INDEX"):
        flags = [x["cost"]<y["cost"] and x["solved"]>=y["solved"] and x["errors"]<=y["errors"]
                 for x,y in zip(own["FULL"],own[arm],strict=True)]
        first = 1+max((i for i,ok in enumerate(flags,1) if not ok),default=0)
        diagnosis["stable_last32_"+arm]=int(all(flags[-32:]))
        for cut in CUTS:
            diagnosis[f"repaid_{arm}_{cut}"]=int(first<=cut)
    return {arm:rows[-1] for arm,rows in own.items()}, diagnosis


if __name__=="__main__":
    results, stats = [],Counter()
    for inputs, hidden, trial in projects("III"):
        project, controls = evaluate(inputs,hidden,trial)
        results.append(project)
        stats.update(controls)
    save(R/"III.json",results)
    save(R/"trajectory-check.json",stats)
