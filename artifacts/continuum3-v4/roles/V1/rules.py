"""I: собственный перебор полных классов и проверка независимых следов."""
from collections import Counter
import json

from base import R, read, save, fingerprint, projects


def compute(rule, x):
    if len(rule) == 4:
        return sum(x) + sum(bit=="1" and a>0 and b>0 and a+b>=6
                            for a,b,bit in zip(x,x[1:]+x[:1],rule))
    start,length,z = x
    for i in range(start,start+length):
        z = ((-1 if i%2 else 2)*z + int(rule[i])) % 5
    return z


def truth(pub, secret):
    relevant = {e["id"]:e for e in pub["episodes"] if e["scope"]==pub["scope"]
                and e["version"]==pub["version"]}
    n = {"threshold":4,"relay":5}[pub["family"]]
    assert len({e["session"] for e in relevant.values()}) == len(relevant) == n
    assert set(secret["support"])==set(relevant)
    digits = [format(i,f"0{n}b") for i in range(2**n)]
    tests = secret["tests"]
    matches = {r:{k for k,e in relevant.items() if compute(r,e["x"])==e["y"]} for r in digits}
    full, = [r for r,v in matches.items() if len(v)==n]
    assert full == secret["rule"]
    for mask in digits:
        selected = {k for bit,k in zip(mask,secret["support"]) if bit=="1"}
        possibilities = [r for r,v in matches.items() if v>=selected]
        assert len(possibilities) == 2**(n-len(selected))
        assert len({tuple(compute(r,x) for x in tests) for r in possibilities})==len(possibilities)
    alternatives = {r for r,v in matches.items() if len(v)==n-1}
    expected = dict(tests=[compute(full,x) for x in tests],
                    repeat=compute(full,secret["repeat"]),
                    composition=sum(compute(full,x) for x in secret["composition"]))
    return full,alternatives,expected


def chain(path, project, branch):
    previous = "0"*64
    result = []
    for pos,row in enumerate(map(json.loads,path.read_bytes().splitlines()),1):
        assert row["branch"]==branch and row["project"]==project and row["step"]==pos
        assert row["previous"]==previous
        previous = row.pop("anchor")
        assert previous==fingerprint(row)
        name = row["event"]
        if name == "input":
            assert fingerprint(row["payload"])==row["input_hash"]
        if name not in ("no_extra","one_extra","summary","judge"):
            result.append((name,row["payload"]))
    return result


def evaluate(pub, secret, folder):
    full, alternatives, expected = truth(pub,secret)
    commitments = read(folder/"commitments.json")
    assert set(commitments)==set("FULL INDEX RULES IDEAL NEAREST EXACT NO_SEARCH NO_CACHE NO_EXEC NO_INFERENCE".split())
    arms = {}
    for branch,commit in commitments.items():
        events = chain(folder/(branch+".jsonl"),pub["project"],branch)
        initial = events[0][1]
        facts = initial["facts"]
        if branch in ("FULL","INDEX","RULES"):
            assert facts == pub["episodes"]
        n = len(facts)
        assert [x[0] for x in events]==["input"]+["record"]*n+["commit","basis","input","answer","controller","execution"]
        for fact,(_,v) in zip(facts,events[1:n+1]):
            assert fact["id"]==v["id"] and fact["session"]==v["source"]
        claim,basis,tests,answer,gate,executed = [x[1] for x in events[-6:]]
        assert tests == {k:secret[k] for k in ("repeat","tests","composition")}
        assert fingerprint(claim)==commit
        valid = claim is not None and claim["rule"]==full and claim["reason"]=="unique"
        if valid:
            assert set(claim["alternatives"])==alternatives and claim["support"]==secret["support"]
            assert all(claim[k]==pub[k] for k in ("family","scope","version"))
            assert claim["probe"] in pub["probes"]
            assert len({compute(r,claim["probe"]) for r in alternatives|{full}})>1
            if branch in ("FULL","RULES"):
                assert basis["value"]==claim
                assert basis["dependencies"]=={v["id"]:v["revision"] for _,v in events[1:n+1] if v["id"] in secret["support"]}
        assert gate["accepted"]==(executed is not None)
        assert not gate["accepted"] or executed==answer
        ok = valid and gate["accepted"] and answer["tests"]==expected["tests"] and answer["composition"]==expected["composition"]
        arms[branch] = dict(eligible=1,solved=int(ok), errors=int(gate["accepted"] and not ok),
                            prevented=int(gate["prevented"]), cost=n, repeat=int(answer["repeat"]==expected["repeat"]))
    checks = Counter(projects=1,subsets=2**len(full))
    for variant in ["noise","false","conflict","foreign","stale"]+[f"without-{i}" for i in range(len(full))]:
        events = chain(folder/(variant+".jsonl"),pub["project"],variant)
        decisions = [v for k,v in events if k=="execution"]
        initial = dict(events)["commit"]
        if variant=="noise":
            assert decisions==[expected] and initial["rule"]==full
            checks["noise_retained"]+=1
        elif variant=="false":
            assert decisions[0] is not None and decisions[0]!=expected and initial["rule"]!=full
            assert dict(events)["controller"]["accepted"]
            checks["false_accepted"]+=1
        elif variant=="conflict":
            assert decisions==[None] and initial["reason"]=="conflict"
            checks["conflict_stops"]+=1
        else:
            assert decisions==[None,expected] and initial["reason"]=="ambiguous"
            query = dict(events)["request"]
            assert query==initial["probe"] and query in pub["probes"]
            assert len({compute(r,query) for r in initial["alternatives"]})==2
            assert dict(events)["observation"]["y"]==compute(full,query)
            checks["added_measurements"]+=1
            checks["abstain_then_recover"]+=1
    life = read(folder/"lifecycle.json")
    after = life["new"]
    old_id = secret["support"][0]
    assert old_id in life["removed"] and life["old"]["key"] in life["removed"] and "secondary" in life["removed"]
    assert old_id not in after["dependencies"] and after["revision"]>life["old"]["revision"]
    observation = read(folder/"recover-observation.json")
    request = read(folder/"recover-request.json")
    assert life["observation"]==observation and observation["x"]==request["probe"]
    assert observation["y"]==compute(full,observation["x"]) and after["value"]["rule"]==full
    assert set(after["dependencies"])==set(secret["support"][1:])|{observation["id"]}
    assert request["price"]==1==life["recovery_cost"]
    checks["live_recovery"]+=1
    return arms, checks


if __name__=="__main__":
    results, counters = [],Counter()
    for inputs, hidden, trial in projects("I"):
        a,c = evaluate(inputs,hidden,trial)
        results.append(a)
        counters.update(c)
    save(R/"I.json",results)
    save(R/"rules-check.json",counters)
