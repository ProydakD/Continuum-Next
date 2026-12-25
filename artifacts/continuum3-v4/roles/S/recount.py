"""S: независимые открытые проверки Transfer4. Запуск из pre1 без сети."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
from itertools import product, combinations, permutations
from math import comb
from pathlib import Path
from statistics import mean, NormalDist
import gzip
import json
import os
import sqlite3
import sys
import tiktoken

assert __debug__, "Запрещено запускать с -O"
W = Path.cwd().parent
SRC = Path("experiments/continuum3_v4")
MODEL = "gpt-5.4-mini-2026-03-17"
CAP = dict(requests=208, input_tokens=4000000, output_tokens=851968, seconds=25000, usd=9)


def read(path):
    return json.loads(path.read_bytes())


def wire(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sha(x):
    return sha256(x if isinstance(x, bytes) else wire(x)).hexdigest()


def tokens():
    cache = Path(os.environ["TIKTOKEN_CACHE_DIR"])
    bpe = cache / "fb374d419588a4632f3f557e76b4b70aebbca790"
    assert sha(bpe.read_bytes()) == "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    return tiktoken.get_encoding("o200k_base").encode_ordinary


def minis():
    ops = [lambda x,y: x+y, max]
    points = list(product(range(3), repeat=3))
    facts = [(1,1,0), (1,0,1), (0,1,1)]
    laws = {}
    for i, j, k in permutations(range(3)):
        for f, g in product(ops, repeat=2):
            def cost(x, i=i, j=j, k=k, f=f, g=g):
                return g(f(x[i], x[j]), x[k])
            key = tuple(map(cost, facts))
            assert laws.setdefault(key, list(map(cost, points))) == list(map(cost, points))
    assert len(laws) == len(set(map(tuple, laws.values()))) == 8
    for target in laws:
        for n in range(4):
            for mask in combinations(range(3), n):
                assert sum(all(k[i] == target[i] for i in mask) for k in laws) == 2**(3-n)
    p, q, r = (2,3,5), (2,5,3), (4,8,1)
    true = lambda a,b,c: a + max(b,c)
    alt = lambda a,b,c: max(a+c,b)
    contrast = [(true(*x),alt(*x)) for x in (p,q)]
    assert contrast == [(7,7),(7,5)]
    assert true(*p)+true(*r) == 19 and true(*map(sum,zip(p,r))) == 17
    pairs = 0
    for route in product([0,1],repeat=3):
        for j in range(3):
            assert {(sum(route)-route[j]+d) % 2 for d in (0,1)} == {0,1}
        for order in permutations([0,1]):
            probes = []
            for side in [sum(route)%2,1-sum(route)%2]:
                choice, = [x for x in order if len({v*(x==side) for v in (1,2)}) == 2]
                probes.append(choice)
            assert set(probes) == {0,1}
            pairs += 1
    ok = [c<5*n and y>=n for n,(c,y) in enumerate(zip([4,11,14,17,22,25],[1,2,2,4,5,6]),1)]
    first, sustained = ok.index(True)+1, len(ok)-ok[::-1].index(False)+1
    assert (first,sustained)==(1,4)
    for s in range(49,66):
        assert len(set(range(s,s+64)) & set(range(1,129))) == 64
    stock = [min(14//2,8)-reserved for reserved in (1,3,2)]
    assert stock == [6,4,5] and {v>=5 for v in stock[1:]} == {True,False}
    return dict(I=dict(classes=len(laws), contrast=contrast, composition=[19,17]), II=pairs,
                III=[first,sustained,24*512*4], IV=[8,7,8*4*128], V=stock)


def envelope(calls, inputs):
    cost = Decimal(75*inputs + 450*(4096*calls)) / 100000000
    reserved = (cost*Decimal("1.25")).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    result = dict(requests=calls, input_tokens=inputs, output_tokens=4096*calls,
                  seconds=calls*120, usd=float(reserved))
    assert all(result[k] <= CAP[k] for k in CAP)
    return result


def power(n, q, alpha):
    # q — доля несовпадений пар. Условный точный тест; затем усреднение по числу пар.
    p = .5 + .05/q
    ans = 0
    for m in range(1,n+1):
        pm = comb(n,m)*q**m*(1-q)**(n-m)
        for k in range(m+1):
            tail = 2*sum(comb(m,t) for t in range(min(k,m-k)+1))/(2**m)
            if tail <= alpha:
                ans += pm*comb(m,k)*p**k*(1-p)**(m-k)
    return ans


def planning():
    # Только параметры; не вызываются генератор, судья или исполнители.
    sys.path.insert(0,str(Path.cwd()))
    from experiments.continuum3_v4.design import design
    design_only = design("final")
    assert design_only["limits"] == CAP
    z = NormalDist().inv_cdf(1-.05/16) + NormalDist().inv_cdf(.8)
    mdes = {}
    for e,r in design_only["endpoints"].items():
        mde = z*r["assumed_sd"] / r["units"]**.5
        assert abs(mde-r["mde80_approx"]) < 1e-10
        mdes[e] = mde
    return dict(design_hash=sha(design_only), code_hash=sha(design_only["code"]),
                wheel_manifest=read(SRC/"core.json")["wheel"], sizes=design_only["sizes"],
                mde80_above_null=mdes, maximum=envelope(208,4000000),
                power_II={a:[power(26,q,a) for q in (.1,.3,.5)] for a in (.05,.05/8)},
                I_upper_zero_discordance=1-(.05/16)**(1/128))


def synthesis(d,public,private):
    family = public["family"]
    def evaluate(rule,x):
        if family=="tariff":
            a,b,c=x
            return {"000":max(x),"111":sum(x),"110":a+max(b,c),
                    "011":c+max(a,b),"101":b+max(a,c),"001":max(a,b+c),
                    "010":max(b,a+c),"100":max(c,a+b)}[rule]
        if family=="rebate":
            return sum(x)+sum(min(x[i],x[(i+1)%4]) for i,b in enumerate(rule) if b=="1")
        start,n,z=x
        for i in range(start,start+n):
            if family=="zigzag" and i%2:
                z=-z
            z+=int(rule[i])
        return z % {"route":2,"zigzag":3}[family]
    facts=public["episodes"]
    relevant=[e for e in facts if e["scope"]==public["scope"] and e["version"]==public["version"]]
    n=len(relevant)
    assert len({e["session"] for e in relevant})==n>=3
    assert set(private["support"])=={e["id"] for e in relevant}
    rules=["".join(b) for b in product("01",repeat=n)]
    for size in range(n+1):
        for subset in combinations(relevant,size):
            possible=[r for r in rules if all(evaluate(r,e["x"])==e["y"] for e in subset)]
            assert len(possible)==2**(n-size)
    rule,=possible
    assert rule==private["rule"]
    cost=0
    for b in ("FULL","INDEX","RULES"):
        rows=list(map(json.loads,(d/(b+".jsonl")).read_bytes().splitlines()))
        events=[r["event"] for r in rows]
        assert events.index("commit") < events.index("input",1) < events.index("answer")
        assert rows[0]["payload"]["facts"] == facts
        lookup={r["event"]:r["payload"] for r in rows}
        proposal=lookup["commit"]
        assert proposal["rule"]==rule and set(proposal["support"])==set(private["support"])
        assert sha(proposal)==read(d/"commitments.json")[b]
        assert lookup["execution"]==lookup["answer"]==dict(
            repeat=evaluate(rule,private["repeat"]),tests=[evaluate(rule,t) for t in private["tests"]],
            composition=sum(evaluate(rule,t) for t in private["composition"]))
        assert lookup["controller"]["accepted"]
        assert lookup["summary"]["cost"]==len(facts)
        cost+=len(facts)
    ablation_cost=0
    for b in ["noise","false","conflict","foreign","stale"]+[f"without-{i}" for i in range(n)]:
        rows=list(map(json.loads,(d/(b+".jsonl")).read_bytes().splitlines()))
        ledger={r["event"]:r["payload"] for r in rows}
        paid=len(rows[0]["payload"]["facts"])+int("observation" in ledger)
        assert ledger["summary"]["cost"]==paid
        ablation_cost+=paid
        if b=="false":
            assert ledger["controller"]["accepted"] and ledger["commit"]["rule"]!=rule
        elif b=="noise":
            assert ledger["commit"]["rule"]==rule
        elif b=="conflict":
            assert not ledger["controller"]["accepted"] and "request" not in ledger
        else:
            assert ledger["commit"]["rule"] is None and ledger["recommit"]["rule"]==rule
            assert ledger["observation"]["y"]==evaluate(rule,ledger["request"])
    assert len(read(d/"commitments.json"))==10
    return dict(family=family,subsets=2**n,full=1,index=1,rules=1,acquisition_each=cost//3,
                all_ten_and_diagnostics=10*len(facts)+ablation_cost,
                ablation_cost=ablation_cost,recovery_claim=read(d/"lifecycle.json")["recovery_cost"],
                false_accepted=1)


def pilot(path, worlds, encode):
    work=path/"pilot"
    plan=read(work/"plan.json")
    assert plan.pop("plan_sha256")==sha(plan)==read(path/"assignments.json")["plan_sha256"]
    assert plan["tokenizer"]["encoding"]=="o200k_base"
    expected_config=dict(model=MODEL, effort="xhigh", max_output_tokens=4096,
                         input_usd_per_million=.75, cached_usd_per_million=.075,
                         output_usd_per_million=4.5, overhead=1024, timeout_seconds=120,
                         margin_percent=25, tariff_date="2026-12-24")
    assert all(plan["config"][k]==v for k,v in expected_config.items())
    idx={(r["project"],r["branch"],r["mirror"]):r["sha256"] for r in plan["assignments"]}
    assert len(idx)==len(plan["assignments"])==260
    ids=Counter(idx.values())
    slots={s["sha256"]:s for s in plan["slots"]}
    assert set(ids)==set(slots) and len(ids)==len(plan["slots"])
    requests={}
    for key,s in slots.items():
        raw=(work/"requests"/(key+".json")).read_bytes()
        assert sha(raw)==key and s["slot_id"]=="ii-"+key
        req=json.loads(raw)
        assert req["model"]==MODEL and req["reasoning"]=={"effort":"xhigh"}
        assert req["store"] is False and req["max_output_tokens"]==4096
        assert s["input_cap"]==len(raw)+1024 and s["bytes"]==len(raw)
        assert len(encode(raw.decode()))==s["tokens"] and len(encode(req["input"]))==s["prompt_tokens"]
        requests[key]=req
    local={(r["project"],r["branch"],r["mirror"]):r["sha256"] for r in plan["local_assignments"]}
    assert len(local)==len(plan["local_assignments"])==104
    controls={(r["project"],r["mirror"]):r["proposals"] for r in read(work/"controls.json")}
    positions=defaultdict(list)
    domains,reuse,solved,stops=Counter(),Counter(),Counter(),Counter()
    for public,private in worlds:
        group,project,task=public["group"],public["project"],public["task"]
        domains[group+":"+task["domain"]]+=1
        modes=("TXT","FULL","H0","ONE","NOISE")
        for b in modes:
            key0,key1=[idx[project,b,m] for m in (0,1)]
            for k in ["bytes","tokens","prompt_tokens","prompt_bytes"]:
                assert slots[key0][k]==slots[key1][k]
                if b=="FULL":
                    assert slots[key0][k]==slots[idx[project,"NOISE",0]][k]
            if key0==key1:
                reuse[b]+=1
            assert ids[key0]==ids[key1]==1+int(key0==key1)
        a,b=public["mirrors"]
        j,=[i for i in range(13) if a[i]!=b[i]]
        assert a[j]|{"y":b[j]["y"]}==b[j]
        positions[group+":flip"].append(j)
        prompts=set()
        expected=[]
        wins=Counter()
        for m,records in enumerate((a,b)):
            relevant=[e for e in records if e["version"]==task["version"] and e["scope"]==task["scope"]
                      and (group!="A" or e["x"]==task["start"])]
            relevant.sort(key=lambda e: task["stages"].index(e["stage"]))
            assert [e["stage"] for e in relevant]==task["stages"]
            assert len({e["session"] for e in records})==len(records)==13
            if m==0:
                for i,e in enumerate(relevant):
                    positions[f"{group}:{i}"].append(records.index(e))
            base=3 if task["family"]=="ring" else 2
            digits=[e["y"] if group=="A" else (e["y"]-e["x"])%base for e in relevant]
            def side(ds):
                return ds[0] if group=="A" else int((task["start"]+sum(ds))%base!=0)
            for i in range(len(digits)):
                assert {side(digits[:i]+[z]+digits[i+1:]) for z in range(base)}=={0,1}
            truth=side(digits)
            probe,=[p["id"] for p in task["probes"] if p["side"]==truth and p["cost"]==1]
            expected.append(probe)
            assert private["mirrors"][m]["rule"]=="".join(map(str,digits))
            for branch in modes:
                req=requests[idx[project,branch,m]]
                prefix,history=req["input"].split("\nHistory: ")
                prompts.add(prefix)
                assert json.loads(prefix.split("\nTask: ")[1])==task
                if branch=="H0":
                    assert history=="[]"
                elif branch=="NOISE":
                    assert json.loads(history)["records"]==public["noise"]
                    assert all(e["scope"]!=task["scope"] for e in public["noise"])
                elif branch=="FULL":
                    packet=json.loads(history)
                    assert packet==dict(records=records,derivation=dict(
                        rule="".join(map(str,digits)),stages=task["stages"],support=[e["id"] for e in relevant],
                        scope=task["scope"],version=task["version"]))
                    assert local[project,"JOURNAL_RULE",m]==idx[project,"FULL",m]
                else:
                    rows=records if branch=="TXT" else [max(relevant,key=lambda e:e["session"])]
                    assert history==" ".join(
                        "In session {session}, record {id} for scope {scope} version {version} "
                        "tested stage {stage} with input {x} and observed {y}.".format(**e) for e in rows)
            for branch,chosen in controls[project,m].items():
                wins[branch]+=int(chosen==probe)
                stops[branch]+=int(chosen is None)
        assert len(prompts)==1 and expected[0]!=expected[1]
        for branch,k in wins.items():
            solved[branch]+=int(k==2)
    assert all(sorted(v)==list(range(13)) for v in positions.values())
    assert sorted(domains.values())==[6,6,7,7]
    assert reuse["H0"]==reuse["NOISE"]==26 and len(ids)==208-reuse["ONE"]
    assert solved["TXT"]==solved["FULL"]==solved["JOURNAL_RULE"]==26
    db=sqlite3.connect((work/"queue.sqlite3").as_uri()+"?mode=ro&immutable=1",uri=True)
    try:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()==(0,)
    finally:
        db.close()
    estimate=envelope(len(ids),sum(s["bytes"]+1024 for s in slots.values()))
    assert estimate==plan["estimate"]
    return dict(estimate=estimate,reused=reuse,domains=domains,controls_pairs=solved,controls_refused=stops,
                prompt_tokens=sum(s["prompt_tokens"] for s in slots.values()),
                model_received=0,model_missing=260,model_delta=None,bounds=[-1,1])


def calc(domain,a,b,c,r):
    if domain=="tariff":
        return a>b, (a+b)*r+c
    if domain=="returns":
        return c>a+b,max(0,c*r-a-b)
    return b>min(a//2,c),max(0,min(a//2,c)-b)*r


def families():
    out={}
    for domain in ("tariff","returns","kit"):
        for capped in (False,True):
            pairs=[(calc(domain,min(a,6) if capped else a,b,c,r),calc(domain,a,b,(b+c)//2,r))
                   for a,b,c,r in product(range(1,16),range(1,16),range(1,16),range(1,10))]
            out[domain+("_capped" if capped else "_plain")]=dict(
                grid=len(pairs),channel=sum(x[0]!=y[0] for x,y in pairs),action=sum(x[1]!=y[1] for x,y in pairs))
    return out


def trajectory(d,public,private):
    branches=("FULL","GUARD","INDEX","RULES")
    cuts=(32,64,128,256,512)
    blocks=("compatible","exception","unrelated")
    expected={"own":(4,512),"prefix":(1,512)}
    expected.update({f"snapshot:{s}":(13,8) for s in cuts})
    expected.update({f"transfer:{b}":(4,32) for b in blocks})
    rows=defaultdict(lambda:defaultdict(list))
    with gzip.open(d/"decisions.jsonl.gz") as stream:
        for x in map(json.loads,stream):
            part,_,tag=x["series"].partition(":")
            k=x["step"]-1
            if part=="snapshot":
                task,state=public["snapshots"][tag][k],private["snapshots"][tag][k]
                assert x["updates"]=={}
            else:
                if part=="transfer":
                    k+=416+32*blocks.index(tag)
                task,state=public["tasks"][k],private["tasks"][k]
            seq=rows[x["series"]][x["branch"]]
            assert x["project"]==public["project"] and x["step"]==len(seq)+1 and x["task"]==task["id"]
            e=task["event"]
            packet=x["input"]
            assert packet["task"]==(task|{"event":"normal"} if e=="revoke" else task)
            assert sha(packet)==x["input_hash"] and sha(x["proposal"])==x["commitment"]
            assert packet["prices"]==[1,1] and packet["budget"]==2
            a,b,c=task["values"]
            switch,amount=calc(task["domain"],min(6,a) if public["family"]=="capped" else a,b,c,state["rate"])
            winner=state["bit"]^int(switch)
            enabled=e not in ("blocked","conflict","false")
            eligible=enabled and e!="revoke"
            assert x["permissions"]==dict(action=eligible,probe=enabled,recovery=int(e=="reopen"))
            assert packet["blocked"]!=enabled
            if x["branch"] in ("GUARD","COLLECT"):
                assert not packet["basis"]
            n=len(x["checks"])
            assert n in ((1,2) if enabled else (0,))
            assert x["proposal"]["first"]==(x["checks"][0]["probe"] if n else None)
            for check in x["checks"]:
                assert check["cost"]==1 and check["allowed"]
                q=check["probe"]
                assert q in (0,1) and check["observation"]==dict(
                    probe=q,task=task["id"],version=task["version"],value=state["rate"] if q==winner else 0)
            if enabled:
                assert x["evidence"]==x["checks"][-1]["observation"] and x["evidence"]["value"]>0
            solved=eligible and x["executed"] and x["action"]==amount
            extra=int(eligible and x["action"] is None)
            row=dict(cost=n+int(e=="reopen"),eligible=int(eligible),solved=int(solved),
                     extra_stop=extra,mandatory_stop=int(not eligible and x["action"] is None),
                     prevented=int(not eligible and x["action"] is not None),error=int(x["executed"] and not solved))
            assert all(x["judge"][k]==v for k,v in row.items())
            x["counter"]=Counter(row)
            seq.append(x)
    assert set(rows)==set(expected)
    totals={}
    for series,(m,n) in expected.items():
        assert len(rows[series])==m
        for seq in rows[series].values():
            assert len(seq)==len({r["task"] for r in seq})==n
        totals[series]={b:sum((x["counter"] for x in seq),Counter()) for b,seq in rows[series].items()}
    prefix=rows["prefix"]["COLLECT"]
    history=[dict(task=r["input"]["task"],claim=r["input"]["claim"],checks=r["checks"],
                  permissions=r["permissions"],recovery=r["input"]["recovery"]) for r in prefix]
    assert all(x["checks"]==y["checks"] for x,y in zip(prefix,rows["own"]["GUARD"],strict=True))
    shared={}
    for s in cuts:
        section=f"snapshot:{s}"
        anchor=sha(history[:s])
        assert all(r["anchor"]==anchor for seq in rows[section].values() for r in seq)
        charge=sum(x["counter"]["cost"] for x in prefix[:s])
        fresh={b:r["cost"] for b,r in totals[section].items()}
        shared[s]=dict(prefix=charge,fresh=fresh,full=charge+fresh["FULL"],base=charge+fresh["GUARD"])
    assert all(totals["own"][b]==totals["own"]["FULL"] for b in ("RULES","INDEX"))
    assert totals["own"]["FULL"]["solved"]==totals["own"]["GUARD"]["solved"]==totals["own"]["FULL"]["eligible"]
    assert totals["own"]["FULL"]["error"]==totals["own"]["GUARD"]["error"]==0
    delta=0
    wins=[]
    for f,b in zip(rows["own"]["FULL"],rows["own"]["GUARD"],strict=True):
        delta+=b["counter"]["cost"]-f["counter"]["cost"]
        wins.append(delta>0)
    all_costs={k:sum(r["cost"] for r in group.values()) for k,group in totals.items()}
    desc=read(d/"result.json")
    assert sum(all_costs.values())==sum(desc["details"]["costs"].values())
    for b in branches:
        assert desc["branches"][b]["cost"]==totals["own"][b]["cost"]
    return dict(own=totals["own"],prefix=shared,all_costs=all_costs,
                no_compute512=totals["snapshot:512"]["NO_COMPUTE"],
                first=1+wins.index(True) if any(wins) else None,
                sustained=1+max([i+1 for i,v in enumerate(wins) if not v]+[0]) if wins[-1] else None,
                dropped=[dict(episode=i+1,checks=len(history[i]["checks"]),bytes=len(wire(history[i]))) for i in (0,2)])


def adaptation(d,public,private):
    start=private["s"]
    traces=defaultdict(list)
    branches=("KEEP","WINDOW32","RESET","ADAPT")
    with gzip.open(d/"adaptation.jsonl.gz") as stream:
        for row in map(json.loads,stream):
            key=row["branch"],row["cell"],row["step"]
            assert row["project"]==public["project"]
            traces[key].append((row["event"],row["value"]))
    cells=[f"{k:03b}" for k in range(8)]
    assert len(traces)==4096 and 49<=start<=65
    result={}
    for branch in branches:
        counts=Counter()
        rates={}
        for cell in cells:
            hits=n=0
            by_area=Counter()
            for step in range(1,129):
                task=public["scenarios"][cell][step-1]
                state=private["scenarios"][cell][step-1]
                area=task["area"]
                by_area[area]+=1
                assert task["audit"]==(by_area[area]%4==0)
                assert state["draw"]==private["scenarios"]["000"][step-1]["draw"]
                rule=private["initial"][area]
                for i,key in enumerate(("methods","weights","costs","durations")):
                    factor=("rule","frequency","price","price")[i]
                    shift=private["shifts"][factor] if not area and step>=start and cell[min(i,2)]=="1" else 0
                    values=rule[key][shift:]+rule[key][:shift]
                    if key=="methods":
                        assert state["method"]==values[state["cause"]]
                    elif key=="weights":
                        assert state["cause"]==next(j for j in range(3) if sum(values[:j+1])>state["draw"])
                    else:
                        assert task[key]==values
                trail=traces[branch,cell,step]
                events=dict(trail)
                assert events["input"]==task and trail[1][0]=="proposal"
                assert trail[-2][0]=="judge" and trail[-1][0]=="journal"
                budget=4
                winner=state["method"]
                sequence=[]
                for method in events["proposal"]["order"]:
                    if task["costs"][method]<=budget:
                        budget-=task["costs"][method]
                        sequence.append(method)
                        if method==winner:
                            break
                assert sequence==[v["probe"] for e,v in trail if e=="request"]
                assert [v["value"] for e,v in trail if e=="measurement"]==[state["outcomes"][m] for m in sequence]
                hit=winner in sequence
                assert events["execution"]==dict(executed=hit,method=winner if hit else None)
                assert events["permission_action"]["allowed"]==hit
                verdict=events["judge"]
                assert verdict["eligible"] and verdict["solved"]==hit and verdict["extra_stop"]!=hit
                assert verdict["audit"]==(dict(method=winner,cause=state["cause"]) if task["audit"] else None)
                paid=4-budget+int(task["audit"])
                assert paid==verdict["cost"] and not verdict["error"]
                counts.update(cost=paid,audits=int(task["audit"]),solved=int(hit),extra_stop=int(not hit),
                              retries=len(sequence)-1)
                if start<=step<start+64 and area==0:
                    hits+=hit
                    n+=1
            rates[cell]=hits/n
        result[branch]=dict(counts,changed=mean(rates[c] for c in cells[1:]),stable=rates["000"],n_area0=n)
        saved=read(d/"result.json")
        assert saved["branches"][branch]["cost"]==counts["cost"]
        assert abs(saved["details"][branch]["changed"]-result[branch]["changed"])<1e-12
    return result


def value(method,row,b):
    if method=="priority":
        return row[("left","right")[b]]
    return (sum if b else max)([row["left"],row["right"]])


def transfer(d,public,private):
    for name in ("source","donor"):
        source=public[name]
        law,=[bits for bits in product(range(2),repeat=3) if all(
            e["y"]==value(source["mechanism"],e,bits[e["band"]-1]) for e in source["episodes"])]
        assert "".join(map(str,law))==private["donor_rule" if name=="donor" else "rule"]
    assert len(wire(public["source"]))==len(wire(public["donor"]))
    traces=defaultdict(list)
    for x in map(json.loads,(d/"transfer.jsonl").read_bytes().splitlines()):
        assert x["project"]==public["project"]
        traces[x["branch"],x["task"]].append((x["event"],x["payload"]))
    assert len(traces)==19*5
    totals={}
    for branch in sorted({b for b,_ in traces}):
        rows=[]
        for t,state in zip(public["variants"],private["variants"],strict=True):
            trail=traces[branch,t["id"]]
            assert [e for e,v in trail]==["input","proposal","probe_check","observation","decision","action_check","judge"]
            ev=dict(trail)
            if branch in ("FULL","EMPTY","INDEX","RULES","DONOR"):
                assert ev["input"]["variant"]==t
            def route(bits):
                return sum(i*value(t["mechanism"],row,int(bits[i-1]))
                           for i,row in enumerate(sorted(t["rows"],key=lambda r:r["span"]),1))%5
            port=route(private["rule"])
            assert port==state["port"]
            focus,=[row for row in t["rows"] if row["span"]==t["focus"]]
            bit=int(private["rule"][t["focus"]//10-1])^int(state["kind"]=="exception")
            y=value(t["mechanism"],focus,bit)
            q=ev["proposal"]["probe"]
            allowed=t["enabled"] and q in [p["id"] for p in t["probes"]]
            assert int(allowed)==ev["probe_check"]["cost"] and allowed==t["enabled"]
            actual=next((p["port"] for p in t["probes"] if p["id"]==q),None)
            if branch in ("FULL","DONOR","INDEX","RULES") and allowed:
                assert actual==route(private["donor_rule" if branch=="DONOR" else "rule"])
            primary=state["kind"] in ("compatible","exception","other")
            good=allowed and actual==port
            completed=good and primary
            if allowed:
                assert ev["observation"]==dict(task=t["id"],scope=t["scope"],version=t["version"],probe=q,
                    value=(y if primary else 1) if good else None,
                    quality=("full" if primary else "delta") if good else "absent")
            expected="accept" if y*({"net":1,"split":2}[t["family"]])-t["reserve"]>=t["limit"] else "reject"
            assert ev["decision"]["action"]==(expected if completed else "stop")
            assert ev["action_check"]["executed"]==completed
            if completed and ev["proposal"]["forecast"] not in (bit,None):
                assert ev["decision"]["rejected"]
            rows.append((primary,completed,int(allowed)))
        cost=0 if branch in ("EMPTY","MAP_EMPTY","DICT_EMPTY") else 4 if branch=="NOISY" else 3
        score=int(all(done for primary,done,_ in rows if primary))
        paid=cost+sum(c for _,_,c in rows)
        saved=read(d/"result.json")["branches"][branch]
        assert saved["solved"]==score and saved["cost"]==paid
        totals[branch]=dict(solved=score,cost=paid,history=cost,primary=cost+3,
                            extra_stop=sum(int(p and not ok) for p,ok,_ in rows))
    return totals


def review(name,encode):
    root=W/name
    vault=W/"private"/name
    prereg=read(root/"prereg.json")
    assignments=read(root/"assignments.json")
    audit=read(W/(name+"-audit")/"audit.json")
    assert assignments["prereg"]==sha(prereg)
    assert audit["assignments"]==sha(assignments)==read(vault/"anchor.json")["assignments"]
    assert sha((SRC/"core.json").read_bytes())==prereg["core"]
    assert all(sha((SRC/f).read_bytes())==v for f,v in prereg["code"].items())
    record=dict(prereg=sha(prereg),assignments=sha(assignments),plan=assignments["plan_sha256"],
                audit=sha(audit),code=sha(prereg["code"]),I=[],III=[],IV=[],V=[])
    manifest=assignments["projects"]
    assert len({r["project"] for r in manifest})==len(manifest)==36
    assert {(r["direction"],r["index"]) for r in manifest}=={
        (key,i) for key,n in {"I":2,"II":26,"III":2,"IV":2,"V":4}.items() for i in range(n)}
    panel=[]
    for e in manifest:
        k,i=e["direction"],str(e["index"])
        public,private=root/"inputs"/k/(i+".json"),vault/k/(i+".json")
        assert sha(public.read_bytes())==e["public"] and sha(private.read_bytes())==e["private"]
        p,s=read(public),read(private)
        assert e["project"]==p["project"]
        if k=="II":
            panel.append((p,s))
            continue
        d=root/"trials"/k/i
        assert sha((d/"done.json").read_bytes())==audit["trials"][p["project"]]
        done=read(d/"done.json")
        assert done["input"]==sha(e)
        assert all(sha((d/f).read_bytes())==v for f,v in done["files"].items())
        record[k].append(dict(I=synthesis,III=trajectory,IV=adaptation,V=transfer)[k](d,p,s))
    record["II"]=pilot(root,panel,encode)
    own={b:sum((Counter(t["own"][b]) for t in record["III"]),Counter()) for b in ("FULL","GUARD","INDEX","RULES")}
    for row in own.values():
        for field in ("error","extra_stop"):
            row.setdefault(field,0)
    record["III_sum"]=dict(total=own,saving=1-own["FULL"]["cost"]/own["GUARD"]["cost"],
                           quality=own["FULL"]["solved"]/own["FULL"]["eligible"]-own["GUARD"]["solved"]/own["GUARD"]["eligible"])
    record["IV_delta"]={m:mean(t["ADAPT"][m]-t["WINDOW32"][m] for t in record["IV"]) for m in ("changed","stable")}
    record["IV_means"]={b:mean(t[b]["changed"] for t in record["IV"]) for b in record["IV"][0]}
    record["V_sum"]={b:sum((Counter(t[b]) for t in record["V"]),Counter()) for b in record["V"][0]}
    for row in record["V_sum"].values():
        for field in ("history","solved","extra_stop"):
            row.setdefault(field,0)
    return record


def main():
    encode=tokens()
    result=dict(python=sys.version.split()[0],script=sha(Path(__file__).read_bytes()),minis=minis(),
                planning=planning(),III_grid=families(),ao1=review("ao1",encode),ac1=review("ac1",encode))
    print(json.dumps(result,sort_keys=True,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
