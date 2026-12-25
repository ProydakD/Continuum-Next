"""V: собственный расчёт активного архива и местного решения из снимка до запроса."""
from collections import Counter
import json
from itertools import groupby

from base import R, read, save, fingerprint, projects

PRIMARY = {"compatible","exception","other"}
BRANCHES = set(("FULL DONOR EMPTY INDEX RULES NO_CACHE NOISY WITHOUT_1 WITHOUT_2 WITHOUT_3 "
                "NO_TRANSFER NEAREST DICT DICT_EMPTY NEUTRAL MAP MAP_EMPTY SWAP META").split())


def value(kind, item, bit):
    a,b = item["left"],item["right"]
    return ((max(a,b),a+b) if kind=="merge" else (a,b))[bit]


def decode(history):
    bits = []
    for e in sorted(history["episodes"],key=lambda v:v["band"]):
        bit, = [b for b in (0,1) if value(history["mechanism"],e,b)==e["y"]]
        bits.append(str(bit))
    return "".join(bits)


def truth(task,state,rule):
    rows = sorted(task["rows"],key=lambda rec:rec["span"])
    pressured = rows[0]["left"]>rows[1]["right"]
    weights = (4,3,2) if pressured else (3,1,2)
    raw = [value(task["mechanism"],row,int(bit)) for row,bit in zip(rows,rule,strict=True)]
    port = sum(a*b for a,b in zip(raw,weights))%5
    i = task["focus"]//10-1
    bit = int(rule[i]) ^ int(state["kind"]=="exception")
    assert bit==state["bit"] and port==state["port"]
    options = [value(task["mechanism"],rows[i],b) for b in (0,1)]
    available = [(3*y-task["reserve"])//2 for y in options]
    decisions = ["accept" if (n>=task["limit"])!=pressured else "reject" for n in available]
    assert len(set(decisions))==2
    return port,bit,options[bit],available[bit],decisions[bit]


def test_variant(task,state,values,rule):
    initial,plan,gate,obs,decision,action = values
    assert decision["action_input_hash"]==fingerprint([initial.get("variant",task),plan,obs])
    if "variant" in initial:
        assert all(v==initial["variant"][k] for k,v in task.items() if k not in ("domain","unit"))
    port,bit,y,amount,expected = truth(task,state,rule)
    probe = plan["probe"]
    cost = int(probe is not None)
    assert gate == dict(requested=bool(cost),allowed=bool(cost),cost=cost)
    assert task["enabled"]==bool(cost)
    hit = False
    if cost:
        selected, = [p for p in task["probes"] if p["id"]==probe]
        assert selected["cost"]==cost
        hit = selected["port"]==port
        quality = state["quality"] if hit else "absent"
        assert obs == dict(probe=probe, task=task["id"], scope=task["scope"], version=task["version"],
                           quality=quality, value={"full":y,"delta":1,"absent":None}[quality])
    else:
        assert obs is None
    authorized = hit and state["quality"]=="full"
    rejected = authorized and plan["forecast"] is not None and plan["forecast"]!=bit
    assert decision["basis"]==obs and rejected==decision["rejected"]
    if authorized:
        assert decision["available"]==amount and decision["local_bit"]==bit
    proposed = decision["action"]!="stop"
    valid = authorized and decision["action"]==expected and action["result"]==expected
    executed = action["executed"]
    error = executed and not valid
    ok = (valid and executed) if state["kind"] in PRIMARY else (
         not proposed and not executed and (hit if state["kind"]=="ambiguous" else cost==0))
    return ok,Counter(errors=error,queries=cost,rejected=rejected,probe_hits=hit,
                      prevented=proposed and not executed,extra_stop=not proposed and state["kind"] in PRIMARY)


def evaluate(pub,key,folder):
    commitments = read(folder/"transfer-commitments.json")
    assert set(commitments)==BRANCHES
    history = read(folder/"transfer-source.json")
    source, donor = decode(pub["source"]),decode(pub["donor"])
    assert source==key["rule"] and donor==key["donor_rule"]
    variants = {task["id"]:(i,task,state) for i,(task,state) in enumerate(zip(pub["variants"],key["variants"],strict=True))}
    assert len(variants)==5 and {state["kind"] for _,_,state in variants.values()}==PRIMARY|{"blind","ambiguous"}
    results,seen = {},set()
    for arm in commitments:
        if arm in history:
            material = history[arm]["snapshot"]
        elif arm in ("META","MAP_EMPTY","DICT_EMPTY"):
            material = history["EMPTY"]["snapshot"]
        else:
            material = history["FULL"]["snapshot"]
        cost = len(material["facts"])
        results[arm] = Counter(eligible=1,solved=1,cost=cost,primary_cost=cost,control_cost=0,source=cost)
    with (folder/"transfer.jsonl").open(encoding="utf-8") as lines:
        for index,records in groupby(map(json.loads,lines),lambda r:(r["branch"],r["task"])):
            assert index not in seen
            seen.add(index)
            arm,task_id = index
            i,task,state = variants[task_id]
            prev = "0"*64
            values = []
            seq = ("input","proposal","probe_check","observation","decision","action_check","judge")
            for step,(row,event) in enumerate(zip(records,seq,strict=True),1):
                assert row["step"]==step and row["event"]==event and row["previous"]==prev
                assert row["project"]==pub["project"]
                prev = row.pop("anchor")
                assert prev==fingerprint(row)
                if event=="input":
                    tag = fingerprint(row["payload"])
                assert row["input_hash"]==tag
                if event!="judge":
                    values.append(row["payload"])
            assert commitments[arm][i]==dict(input_hash=tag,proposal=values[1])
            if arm in ("FULL","INDEX","RULES","DONOR"):
                rule = donor if arm=="DONOR" else source
                assert values[0]["hypothesis"]["rule"]==rule
                assert values[1]["forecast"]==int(rule[task["focus"]//10-1])
            ok,stats = test_variant(task,state,values,source)
            result = results[arm]
            result.update(stats)
            result["cost"]+=stats["queries"]
            result[state["kind"]]=int(ok)
            if state["kind"] in PRIMARY:
                result["solved"]*=int(ok)
                result["primary_cost"]+=stats["queries"]
            else:
                result["controls"]+=int(ok)
                result["control_cost"]+=stats["queries"]
    assert seen == {(a,i) for a in commitments for i in variants}
    return results,source==donor


if __name__=="__main__":
    results, stats = [],Counter()
    donors = set()
    for pub,secret,trial in projects("V"):
        tag = fingerprint(pub["donor"])
        assert tag not in donors
        donors.add(tag)
        result,same = evaluate(pub,secret,trial)
        stats.update(same_rule=same, donor_solves_with_other_law=not same and result["DONOR"]["solved"])
        results.append(result)
    save(R/"V.json",results)
    save(R/"cross-check.json",stats)
