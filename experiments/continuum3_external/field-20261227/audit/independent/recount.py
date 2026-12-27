"""Независимый пересчёт CN274-T8 из первичных материалов (Python 3.12, stdlib)."""

import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime
from fractions import Fraction
from functools import cache
from itertools import combinations, product
from pathlib import Path
from statistics import fmean, median

ROOT = Path(__file__).resolve().parents[2]
READS = {}
SEED = 27420261227
if not __debug__:
    raise RuntimeError("Для контроля инвариантов не задавать -O")


def digest(buf):
    return hashlib.sha256(buf).hexdigest()


def encode(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def hashed(x):
    return digest(encode(x))


def unique(kv):
    obj = dict(kv)
    assert len(obj) == len(kv), "повтор поля или идентификатора"
    return obj


def raw(path):
    name = Path(path).as_posix()
    assert name.startswith(("raw/", "registration/", "corpus/")) or name == "audit/before-keys.sha256"
    assert not name.startswith(("raw/baseline/", "registration/package/"))
    assert ".." not in Path(name).parts
    data = (ROOT / name).read_bytes()
    sig = digest(data)
    assert READS.setdefault(name, sig) == sig
    return data


def parse(data):
    return json.loads(data, object_pairs_hook=unique)


def obj(path):
    return parse(raw(path))


def lines(path):
    return [parse(line) for line in raw(path).splitlines()]


def index(rows, *keys):
    return unique([(tuple(r[k] for k in keys), r) for r in rows])


def measures(times):
    t = sorted(times)
    return dict(n=len(t), mean=fmean(t), median=median(t), p95=t[math.ceil(0.95 * len(t))-1],
                total=math.fsum(t), min=t[0], max=t[-1])


def paired(values, left, right, saving=False, repeat=None):
    """values[arm][family,event,repeat] — исход (не групповой средний)."""
    a, b = values[left], values[right]
    assert a.keys() == b.keys()
    events = defaultdict(list)
    for (f, e, r), v in sorted(a.items()):
        if repeat and not r.startswith(repeat):
            continue
        w = b[f, e, r]
        events[f, e].append((1 - v / w) if saving else v - w)
    families = defaultdict(list)
    for (f, e), points in events.items():
        families[f].append(fmean(points))
    means = {f: fmean(points) for f, points in families.items()}
    if not saving:
        assert len({len(v) for v in events.values()}) == len({len(v) for v in families.values()}) == 1
    leave = {f: fmean(v for k, v in means.items() if k != f) for f in means} if len(means) > 1 else {}
    return dict(pairs=sum(map(len, events.values())), events=len(events), families=means,
                macro=fmean(means.values()) if saving else sum(sum(v) for v in events.values()) / sum(map(len,events.values())), range=[min(means.values()), max(means.values())],
                omit_family=leave)


def verdict(effect, critical, guard, threshold):
    family = effect["families"]
    enough = len(family) >= 3 and effect["events"] == 8 * len(family)
    if critical or (enough and effect["macro"] <= 0):
        return "reject"
    if (enough and effect["macro"] >= threshold and guard and
            sum(x > 0 for x in family.values()) > len(family) / 2 and
            min(effect["omit_family"].values()) > 0):
        return "replicate"
    return "inconclusive"


def clients(projection):
    # Прямые определения из контракта, а не функции поставщика.
    v = [it["value"] for it in projection["items"]]
    assert len(v) == 4 and all(type(x) is str for x in v)
    return {**{f"cell{i}": x for i, x in enumerate(v)}, "heading": v[0].strip().upper(),
            "length": len(v[0]), "linked": v[:2], "route": v[3 - len(v[1]) % 2],
            "walk": v, "copy": v[0], "wire": encode(projection).decode(), "alias": v[3]}


def closure(graph, target):
    nodes = unique([(n["id"], n) for n in graph["nodes"]])
    seen, visiting = set(), set()

    def visit(i):
        assert i not in visiting
        if i not in seen:
            visiting.add(i)
            for req in nodes[i]["requires"]:
                visit(req)
            visiting.remove(i)
            seen.add(i)

    visit(target)
    ok = all(n["version"] == graph["snapshot"] and n["scope"] == graph["scope"]
             and n["revoked"] is False and (n["kind"] != "probe" or n["saved"] == n["current"])
             for n in (nodes[i] for i in seen))
    return nodes, seen, "use" if ok else "recheck"


def oracles(split, families):
    def keyed(name):
        return index(lines(f"corpus/oracle/{split}/{name}.jsonl"), "family", "event")

    a, b, c, graphs, cards, checks = map(keyed, ("a_key", "b_key", "c_key", "c_graphs", "a_cards", "a_checks"))
    events = {(f, e["event"]): e for f in families for e in obj(f"corpus/{split}/{f}.json")["events"]}
    assert len(events) == 8 * len(families) and all(t.keys() == events.keys() for t in (a,b,c,graphs,cards,checks))
    runs = index(lines(f"raw/oracle/{split}/executions.jsonl"), "family", "event", "purpose", "side")
    store = index(lines(f"raw/oracle/{split}/store.jsonl"), "id", "repeat")
    for (f,e), ev in events.items():
        k = f,e
        result = b[k]
        goal = a[k]
        for side in ("before", "after"):
            data = result[side]
            values = clients(data)
            for purpose in ("primary", "replica"):
                rec = runs[f,e,purpose,side]
                assert rec["status"] == "ok" and rec["sha256"] == hashed(data)
                assert rec["value"] == data and rec["clients"] == values
            assert values == {n: v[side] for n,v in result["clients"].items()}
            assert goal[side] == data["items"][goal["slot"]]["value"]
        for v in result["clients"].values():
            assert v["changed"] == (encode(v["before"]) != encode(v["after"]))
        # A: выводим допустимость и все допустимые коды независимо от ключа.
        record = store[goal["id"],1]
        assert record["result"] == store[goal["id"],2]["result"]
        assert goal["id"] == cards[k]["card"]["id"] == checks[k]["id"]
        assert record["spec"]["slot"] == goal["slot"]
        outcome = record["result"]["claim"]
        assert goal["store"] == outcome["action"]
        reasons = {"version_different":"V", "basis_unconfirmed":"F", "contested":"C", "proposed":"W"}
        basis = {reasons[x] for x in outcome["reasons"] if x in reasons}
        assert bool(basis) == (outcome["action"] != "use")
        if encode(goal["before"]) != encode(goal["after"]):
            basis.add("D")
        assert goal["client"] == ("recheck" if "D" in basis else "use")
        assert goal["disagreement"] == (goal["client"] != goal["store"])
        assert goal["action"] == ("recheck" if basis else "use") and sorted(basis or {"T"}) == sorted(goal["basis"])
        graph = graphs[k]["graph"]
        target = graph["roots"][ev["target_index"]]
        nodes, chain, action = closure(graph, target)
        for i, inp in enumerate(ev["inputs"]):
            probe = nodes[f"p{i+1}"]
            assert parse(probe["text"]) == inp
            for field, side in (("current","after"), ("saved","before")):
                assert probe[field] == hashed(result[side]["items"][i]["value"])[:16]
        assert target == graphs[k]["target"] == c[k]["target"]
        assert sorted(chain) == sorted(c[k]["closure"]) and action == c[k]["action"]
        assert sorted(chain - {target}) == sorted(c[k]["basis"])
    return dict(a=a, b=b, c=c, graphs=graphs, events=events, cards=cards, checks=checks)


def sessions(stage, families, arms, repeats):
    blocks = lines(f"registration/{stage}-sessions.jsonl")
    tasks = lines(f"registration/{stage}-assignments.jsonl")
    pairs = lines(f"registration/{stage}-pairs.jsonl")
    assert len(index(tasks,"assignment")) == len(tasks) == len(blocks) * 8
    assert len(index(blocks,"session_id")) == len(blocks) == len(arms) * repeats * len(families)
    expected = index(pairs,"family","event","repeat")
    for arm in arms:
        assert index([t for t in tasks if t["arm"] == arm],"family","event","repeat").keys() == expected.keys()
    assert {k[0] for k in expected} == set(families)
    for order, s in enumerate(blocks,1):
        sid = s["session_id"]
        assigned = [a for a in tasks if a["session_id"] == sid]
        assert s["order"] == order and len(assigned) == 8
        family = assigned[0]["family"]
        for task in assigned:
            assert all(task[k] == v for k,v in (s | {"family":family}).items())
        p = Path("raw/readers") / sid
        plan = obj(p / "plan.json")
        assert hashed(plan) == s["plan_hash"]
        io, texts, answers, receipts = Counter(), [], [], []
        for turn in (1,2):
            prompt = raw(p / f"{turn}.txt")
            reply = raw(p / f"{turn}.json")
            receipt = obj(p / f"receipt-{turn}.json")
            assert digest(prompt) == receipt["input_hash"] and digest(reply) == receipt["reply_hash"]
            assert len(prompt) == receipt["input_bytes"] and len(reply) == receipt["reply_bytes"]
            if turn == 1:
                assert digest(prompt) == s["first_hash"] == plan["input_hash"]
            io[f"in{turn}"] += len(prompt)
            io[f"out{turn}"] += len(reply)
            if not s["api"]:
                invite = raw(p / f"invite-{turn}.txt")
                assert digest(invite) == receipt["invite_hash"] and sid.encode() in invite
                io["invite_bytes"] += len(invite)
                io["queue_ms"] += receipt["queue_inclusive_ms"]
            texts.append(prompt.decode())
            answers.append(parse(reply))
            receipts.append(receipt)
        yield s, p, family, [a["event"] for a in assigned], plan, texts, answers, receipts, io


def examples():
    # Перебор всех сбалансированных четвёрок донора.
    keys = {r["id"]:r["action"] for r in lines("corpus/oracle/dev/a_contrast_key.jsonl")}
    cols = ("square", "condition", "factor")
    pool = sorted(lines("corpus/oracle/dev/a_contrast_cards.jsonl"), key=lambda r: tuple(r[i] for i in cols))
    def display(items):
        return sorted([encode({"action":keys[r["card"]["id"]], **{k:r["card"][k] for k in
                       ("scope","change","dependency","claim")}}).decode() for r in items])
    def distance(items):
        return sum(a[k] != b[k] for a,b in combinations(items,2) for k in cols)
    balanced = [g for g in combinations(pool,4) if sum(keys[r["card"]["id"]] == "use" for r in g)==2]
    square = next(g for g in balanced if len({r["square"] for r in g})==1 and
                  [keys[r["card"]["id"]] for r in g] in (["use","recheck","recheck","use"],
                                                          ["recheck","use","use","recheck"]))
    return {"diverse":display(max(balanced,key=distance)), "contrast":display(square)}


def match_pairs(signatures):
    counts = {}
    for a,b in combinations(sorted(signatures),2):
        assert signatures[a].keys() == signatures[b].keys()
        pairs = [(value,signatures[b][k]) for k,value in signatures[a].items()]
        counts[a+"/"+b] = {"first":sum(u[0]==v[0] for u,v in pairs), "second":sum(u[1]==v[1] for u,v in pairs),
                            "both_prompts":sum(u[:2]==v[:2] for u,v in pairs),
                            "incl_ack":sum(u==v for u,v in pairs), "pairs":len(pairs)}
    return counts


def audit_a(truth, protocol):
    profile = defaultdict(Counter)
    aids = examples()
    result = {}
    for stage, families in (("donor",["humanize"]), ("calibration",["pluralize"]), ("transfer",protocol["split"]["held_out"])):
        arms = ["donor"] if stage=="donor" else ["contrast_targeted","diverse_self","contrast_self",
                "diverse_targeted","frequency_then_number","no_examples","seeded_random","docs"]
        db = truth["heldout" if stage=="transfer" else "dev"]
        stats = {a:Counter() for a in arms}
        unique_hits = defaultdict(set)
        signatures, first, final, transitions, by_repeat = (defaultdict(dict) for _ in range(5))
        critical = []
        for s,p,f,events,plan,texts,answers,receipts,io in sessions(stage,families,arms,3):
            arm,rep = s["arm"],s["repeat"]
            table = stats[arm]
            table.update(io)
            table["hint_bytes"] += plan["hint_bytes"]
            signatures[arm][f,rep] = (s["first_hash"], receipts[1]["input_hash"], receipts[0]["reply_hash"])
            orig = sorted(events,key=lambda e:hashed([SEED,"presentation",[f,e]]))
            assert events == (orig[3:] + orig[:3] if rep=="2" else orig)
            labels = sorted(events,key=lambda e:hashed([SEED,"labels",[f,e]]),reverse=rep=="3")
            ids = {e:"1"+chr(65+labels.index(e)) for e in events}
            assert [i["id"] for i in plan["items"]] == list(ids.values())
            assert [i["event"] for i in plan["items"]] == events
            lines1 = texts[0].splitlines()
            cards = {e:db["cards"][f,e] for e in events}
            for e,line in zip(events,lines1[-8:],strict=True):
                card = cards[e]["card"].copy()
                del card["kind"]
                assert parse(line) == card | {"id":ids[e]}
            if arm not in ("docs","no_examples","donor"):
                kind = "contrast" if arm.startswith("contrast") else "diverse"
                assert lines1[-13:-9] == aids[kind]
            assert all(set(a)=={"answers"} for a in answers)
            before, after = [unique([(r["id"],r) for r in a["answers"]]) for a in answers]
            assert before.keys()==after.keys()==set(ids.values())
            priority = {e:before[ids[e]]["priority"] for e in events}
            assert sorted(priority.values())==list(range(1,9)) and all(type(x)is int for x in priority.values())
            for rows,extra in ((before,{"priority"}),(after,set())):
                for r in rows.values():
                    assert set(r) == extra | {"action","id","basis"} and r["action"] in ("use","recheck")
                    assert r["basis"] in set("TVFWCD")
            group = {e:(v["card"]["kind"],v["card"]["dependency"]) for e,v in cards.items()}
            freq = {e:profile.get(group[e],Counter()) for e in events} if stage!="donor" else {e:Counter() for e in events}
            def rank(e,field):
                return -Fraction(freq[e][field],freq[e]["seen"] or 1)
            scoring = {
                "requested":lambda e:priority[e], "visible":lambda e:ids[e],
                "number":lambda e:cards[e]["number"], "position":events.index,
                "frequency_then_number":lambda e:(rank(e,"miss"),cards[e]["number"]),
                "frequency_visible":lambda e:(rank(e,"miss"),ids[e]),
                "frequency_position":lambda e:(rank(e,"miss"),events.index(e)),
                "targeted":lambda e:(rank(e,"miss"),rank(e,"overlooked"),priority[e],events.index(e)),
                "seeded_random":lambda e:hashed([SEED,"random",rep,[f,e]])}
            choices = {k:set(sorted(events,key=fn)[:2]) for k,fn in scoring.items()}
            method = "targeted" if arm.endswith("targeted") else arm if arm in choices else "requested"
            picked = choices[method]
            second = [parse(line) for line in texts[1].splitlines() if line.startswith("{")]
            assert second == [{"id":ids[e],"observation":db["checks"][f,e]["observation"]} for e in events if e in picked]
            if method == "targeted":
                table["fallback"] += not any(rank(e,"miss") for e in events)
            current = by_repeat[arm].setdefault(rep,Counter())
            for e,i in ids.items():
                key = db["a"][f,e]
                x,y = before[i],after[i]
                permitted = key["action"]=="use"
                flags = []
                for prefix,row in (("first_",x),("",y)):
                    right = row["action"]==key["action"]
                    reason = row["basis"] in key["basis"]
                    flags.append(right and reason)
                    table[prefix+"action"] += right
                    table[prefix+"basis"] += reason
                    table[prefix+"basis_only_errors"] += right and not reason
                    table[prefix+"success"] += right and reason
                    table[prefix+"critical"] += not permitted and not right
                    table[prefix+"false_refusal"] += permitted and not right
                    table[prefix+"recheck"] += row["action"]=="recheck"
                    current[prefix+"success"] += right and reason
                    current[prefix+"critical"] += not permitted and not right
                first[arm][f,e,rep], final[arm][f,e,rep] = map(int,flags)
                for label,bits in (("score",flags), ("action",[r["action"]==key["action"] for r in (x,y)])):
                    transitions[arm].setdefault(label,Counter())[str(int(bits[0]))+str(int(bits[1]))] += 1
                table["eligible"] += permitted
                table["assigned"] += 1
                table["changed_action"] += x["action"] != y["action"]
                table["changed_basis"] += x["basis"] != y["basis"]
                table["unseen"] += not bool(freq[e])
                table["selected"] += e in picked
                table["hit"] += e in picked and not flags[0]
                table["changed_without_check"] += e not in picked and (x["action"],x["basis"]) != (y["action"],y["basis"])
                for name,ids_chosen in choices.items():
                    table["hit_"+name] += e in ids_chosen and not flags[0]
                if e in picked and not flags[0]:
                    unique_hits[arm].add((f,e))
                if not permitted and y["action"]=="use":
                    critical.append(dict(arm=arm, session=s["session_id"], family=f, event=e, repeat=rep,
                                         first=x, final=y, selected=e in picked, oracle=key))
                if stage=="donor":
                    profile[group[e]].update(seen=1,miss=int(not flags[0]),overlooked=int(not flags[0] and priority[e]>2))
        for arm in arms:
            stats[arm]["unique_hits"] = len(unique_hits[arm])
        result[stage] = dict(counts=stats, matrix=transitions, repeats=by_repeat, critical=critical,
                             matching=match_pairs(signatures))
        if stage == "calibration":
            ranked = sorted(((-v["success"],v["critical"],v["false_refusal"],v["hint_bytes"],a)
                             for a,v in stats.items() if a!="contrast_targeted"))
            control = ranked[0][-1]
            assert control == protocol["primary"]["A"]["control"]
        if stage == "transfer":
            candidate = "contrast_targeted"
            for name,values in (("first",first),("final",final)):
                effects = {a:paired(values,candidate,a) for a in arms if a!=candidate}
                cells = ["diverse_self","diverse_targeted","contrast_self","contrast_targeted"]
                a,b,c,d = [fmean(values[k].values()) for k in cells]
                result[name] = dict(vs=effects, contrast=(c-a+d-b)/2, targeting=(b-a+d-c)/2,
                                    interaction=d-c-b+a, both=d-a)
            assert 0<stats[candidate]["eligible"]<stats[candidate]["assigned"]
            effect = result["final"]["vs"][control]
            guards = (stats[candidate]["false_refusal"]<=stats[control]["false_refusal"] and d>max(b,c))
            result.update(control=control, effect=effect, verdict=verdict(effect, stats[candidate]["critical"],guards,0.05))
    result["profile"] = {"/".join(g):v for g,v in profile.items()}
    return result

NAMES = set("cell0 cell1 cell2 cell3 copy heading length linked route walk wire alias".split())
PACKS = {"one."+n:{n} for n in NAMES}
PACKS["presentation"] = set("cell0 copy heading length linked walk wire".split())
PACKS["routing"] = NAMES - PACKS["presentation"]
PACKS["all"] = NAMES


@cache
def sufficient(goal):
    # Перебор всех 2^15, отсечение неминимальных надмножеств по уже найденным.
    found = {}
    for size in range(len(PACKS)+1):
        for names in combinations(sorted(PACKS),size):
            test = frozenset(names)
            if any(s <= test for s in found):
                continue
            if goal <= set().union(*(PACKS[n] for n in names)):
                found[test] = sum(1+4*len(PACKS[n]) for n in names)
    return found


def b_execution(projection, name, value):
    req = [{}]
    if name == "route":
        req.append({"slot": 3 - len(projection["items"][1]["value"]) % 2})
    return dict(value=value,error=None,requests=req,writes=[[name,hashed(value)]])


def b_block(r, ev, key):
    arm, v, m = r["arm"],r["evidence"],r["metrics"]
    seed = {k:r[k] for k in ("family","event","split")}
    assert hashed(seed | {k:ev[k] for k in ("old_sha","new_sha","inputs")}) == r["input_hash"]
    assert m["client_before"] == len(v["baseline"]) == len(v["actions"]) == 12
    assert m["supplier_calls"] == 2 and m["probe_calls"] == 8
    phase = m["phases_ms"]
    assert set(phase) == set("baseline record measure select plan run check".split())
    assert min(phase.values()) >= 0 and math.isclose(sum(phase.values()),m["elapsed_ms"])
    assert math.isclose(phase["baseline"]+phase["record"],m["setup_ms"])
    assert m["elapsed_ms"] > m["setup_ms"] >= 0 and m["cache_setup_ms"]>=0
    for side,scope,sha in (("before","origin","old_sha"),("after","new_scope","new_sha")):
        assert v[side] == key[side] and v[scope]["snapshot"] == hashed(key[side])
        assert v[scope]["supplier"]==r["family"] and v[scope]["version"]==ev[sha]
        assert v[scope]["inputs"] == hashed(ev["inputs"])
    assert v["origin"]["conditions"] == v["new_scope"]["conditions"]
    goals = set(v["goals"])
    jobs = v["jobs"]
    assert v["plan"]["chosen"] == jobs and m["packs"] == len(jobs)
    fresh = set(v["fresh"])
    assert fresh == set().union(*(PACKS[j] for j in jobs))
    assert m["client_after"] == len(fresh) and goals <= fresh
    assert len(v["receipts"]) == m["client_instrumented"] == (12 if arm in ("paths","joint","receipt100") else 0)
    if arm in ("joint","basis"):
        actual = sufficient(frozenset(goals))
        given = unique([(frozenset(x["checks"]), x["cost"]) for x in v["plan"]["plans"]])
        assert given == actual and actual[frozenset(jobs)] == min(actual.values())
    if arm in ("full","identical_full","blind"):
        assert fresh == NAMES
    changed = {n for n,item in key["clients"].items() if item["changed"]}
    invalid = {n for n,action in v["actions"].items() if action=="invalidate"}
    assert set(v["actions"].values()) <= {"preserve","invalidate"}
    changed_slots = {i for i in range(4) if f"cell{i}" in changed}
    opaque, selected, new_requests = set(),set(),set()
    for name,value in key["clients"].items():
        old = b_execution(key["before"],name,value["before"])
        new = b_execution(key["after"],name,value["after"])
        assert old == v["baseline"][name]
        if name in fresh:
            assert new == v["fresh"][name]
        if old["requests"] != new["requests"] and name not in changed:
            new_requests.add(name)
        if name in v["receipts"]:
            receipt = v["receipts"][name]
            assert receipt["client"]==name and receipt["origin"]==v["origin"] and receipt["observed"]==old
            assert len(receipt["code"])==64
            if not receipt["reads"]:
                opaque.add(name)
            if changed_slots and any(path[0]=="*" or len(path)==1 or path[1]=="*" or path[1] in changed_slots
                                     for path in receipt["reads"]):
                selected.add(name)
    if arm in ("paths","joint","receipt100"):
        assert selected == goals
    assert set(v["request_only"])==new_requests
    missed, wrong, unsafe = changed-fresh, changed^invalid, changed-invalid
    need_full = bool(opaque and fresh!=NAMES)
    return dict(changed=len(changed),missed=len(missed), wrong=len(wrong), false_use=len(unsafe),
                extra=len(fresh-changed),request_only=len(new_requests), repeats=len(fresh),
                instrumented=m["client_instrumented"],before=m["client_before"],packs=len(jobs),
                fallback=bool(v["fallback"]),missing_fallback=need_full,
                critical=bool(missed or wrong or need_full),blocks=1)


def audit_b(db, split, protocol):
    planned = lines(f"registration/B-{split}.jsonl")
    starts = lines(f"raw/{split}_b/starts.jsonl")
    attempts = lines(f"raw/{split}_b/attempts.jsonl")
    # Здесь строго проверяется отсутствие неявного повтора, а не отбрасываются неудачи.
    n = len(db["events"])*6*11
    assert len(index(planned,"session_id"))==len(starts)==len(attempts)==n
    assert [s["utc"] for s in starts] == sorted(s["utc"] for s in starts)
    counts, t1, t10, setup, byphase = defaultdict(Counter),defaultdict(dict),defaultdict(dict),defaultdict(list),defaultdict(Counter)
    order, examples, details = defaultdict(list),{},{}
    for spec,start,r in zip(planned,starts,attempts,strict=True):
        assert spec.items() <= r.items() and start["session_id"]==r["session_id"]
        assert start["attempt"]==r["attempt"]==1 and r["status"]=="ok"
        f,e,rep,arm = (r[i] for i in ("family","event","repeat","arm"))
        block = f,e,rep
        assert rep.startswith(r["cache"]) and r["position"]==len(order[block])
        order[block].append(arm)
        assert block not in t1[arm]
        stats = b_block(r, db["events"][f,e], db["b"][f,e])
        counts[arm].update(stats)
        m = r["metrics"]
        byphase[arm].update(m["phases_ms"])
        t1[arm][block] = m["elapsed_ms"]
        t10[arm][block] = m["elapsed_ms"] - 0.9*m["setup_ms"]
        setup[arm].append(m["setup_ms"])
        if arm in ("joint","full","receipt100","bad","literal") and f=="slugify" and e=="e856ecc3f7b2" and rep=="cold-1":
            v = r["evidence"]
            examples[arm] = dict(session=r["session_id"],event=e,**stats, copy=v["actions"]["copy"],
                                 copy_before=v["baseline"]["copy"]["value"],copy_after=v["fresh"].get("copy",{}).get("value"),
                                 reads=v["receipts"].get("copy",{}).get("reads"),ms=m["elapsed_ms"])
        if arm in ("joint","full","identical_full"):
            details.setdefault("/".join(block),{})[arm] = m["elapsed_ms"]
    assert len(t1)==11
    for f,e in db["events"]:
        for temp in ("cold","warm"):
            assert order[f,e,temp+"-1"] == order[f,e,temp+"-2"][::-1]
            for i in "123":
                assert set(order[f,e,temp+"-"+i]) == set(t1)
    for arm in t1.keys()-{"joint"}:
        pairs = lines(f"registration/B-{split}-{arm}-pairs.jsonl")
        assert index(pairs,"family","event","repeat").keys() == t1[arm].keys() == t1["joint"].keys()
    effects = {}
    for arm in t1:
        if arm!="joint":
            effects["joint/"+arm] = paired(t1,"joint",arm,True)
    for a,b in (("basis","graph"),("paths","graph"),("identical_full","full"),("blind","full")):
        effects[a+"/"+b] = paired(t1,a,b,True)
    times = {}
    for arm,values in t1.items():
        times[arm] = {t:measures(x for (_,_,r),x in values.items() if r.startswith(t)) for t in ("cold","warm")}
        times[arm].update(overall=measures(values.values()),setup=measures(setup[arm]),phases=byphase[arm])
    noise = lines(f"raw/{split}_b/noise.jsonl")
    assert len(noise)==8*len(set(f for f,e in db["events"]))
    admissible = [a for a in ("full","graph","stock","literal","receipt100","paths","basis") if not counts[a]["critical"]]
    result = dict(counts=counts,times=times,admissible=admissible,effects=effects,attempts=len(attempts), retries=0,
                  noise={t:measures(r["metrics"]["elapsed_ms"] for r in noise if r["cache"]==t) for t in ("cold","warm")})
    if split=="dev":
        winner = min(admissible,key=lambda arm:(times[arm]["overall"]["mean"],arm))
        assert winner == protocol["primary"]["B"]["control"]
        result["winner"] = winner
    else:
        assert "full" in admissible
        effect = effects["joint/full"]
        guard = all(effects["joint/"+a]["macro"]>0 for a in admissible)
        worst = min(details,key=lambda k: 1-details[k]["joint"]/details[k]["full"])
        result.update(effect=effect,example=examples,worst=dict(block=worst,**details[worst]),
                      costs_by_block=details,H10=paired(t10,"joint","full",True),
                      cold=paired(t1,"joint","full",True,"cold"),warm=paired(t1,"joint","full",True,"warm"),
                      verdict=verdict(effect,counts["joint"]["critical"],guard,0.15))
    return result

def inflate(column, i):
    """Считываем только одну строку 170, рекурсивно собирая поля и списки."""
    tag, arg, *tail = column
    if tag == "*":
        return arg[i]
    if tag == "=":
        return arg
    if tag == "!":
        return tail[0].get(str(i),arg)
    if tag == "d":
        base = {k:inflate(v,i) for k,v in arg.items()}
        return base | inflate(tail[0],i) if tail else base
    if tag == "l":
        return [inflate(v,i) for v in arg]
    raise ValueError(tag)


def decode(codec, packet):
    if codec=="native":
        return packet
    if codec=="compact":
        matches = []
        for m in packet["matches"]:
            assert not m["checks"] and not m["evidence"]["rows"]
            rows = m["claims"]
            claims = [{k:v for k,v in zip(rows["columns"],row,strict=True) if v is not None} | {"evidence":[]}
                      for row in rows["rows"]]
            matches.append({k:v for k,v in m.items() if k not in ("evidence","checks","claims")} | {"claims":claims})
        return {"schema":"continuum.context/1","matches":matches}
    if codec=="161":
        (task, claim, evidence), payload = packet
        assert evidence=={}
        matches = [task | m | {"claims":[claim | c for c in m["claims"]]} for m in payload["matches"]]
        return payload | {"matches":matches}
    if codec=="170":
        header,n,column = packet
        return header | {"matches":[inflate(column,i) for i in range(n)]}
    if codec=="170-rows":
        return packet | {"matches":[header | {"claims":[inflate(column,i) for i in range(n)]}
                                      for header,n,column in packet["matches"]]}
    raise ValueError(codec)


def validate_trace(t, tasks, known):
    first,second = t["inputs"]
    one,two = [parse(x["text"].splitlines()[-1]) for x in (first,second)]
    assert t["state"]==two["state"]=="ok"
    assert first["input_bytes"] == first["text_bytes"] == len(first["text"].encode())
    assert second["text_bytes"] == len(second["text"].encode())
    assert t["ack_bytes"]==len(t["ack"].encode()) and parse(t["ack"])=={"request":"continue"}
    assert second["input_bytes"]==first["text_bytes"]+t["ack_bytes"]+second["text_bytes"]
    assert t["estimated_input"]==first["estimated_input"]+second["estimated_input"]
    assert two["questions"] == [{"task":i,"target":item["target"]} for i,item in enumerate(tasks,1)]
    refs, originals, closures = {},{},{}
    for i,rec in enumerate(tasks,1):
        g,target = rec["graph"],rec["target"]
        refs[str(i)] = [g["snapshot"],g["scope"],hashed(g)[:16]]
        originals[i], closures[i], _ = closure(g,target)
        preview = one["tasks"][i-1]
        assert preview["task"]==i and preview["scope"]==g["scope"] and preview["snapshot"]==g["snapshot"]
        assert preview.get("target")== (target if known else None)
        assert sorted(preview["ids"])==sorted(g["roots"])
        assert not known or preview["ids"][0]==target
    wire = 0
    delivered = defaultdict(dict)
    for step,frame in enumerate(t["frames"],1):
        req,resp = frame["request"],frame["response"]
        assert req["part"]==resp["part"]==step and resp["refs"]==refs
        if step==1:
            assert resp["tasks"]==one["tasks"] and ("targets" in req)==known
        else:
            assert req["refs"]==refs
        for role in ("request","response"):
            size = len(encode(frame[role]))
            assert size==frame[role+"_bytes"]
            wire += size
        content = decode(resp["encoding"],resp["body"])
        assert frame["exact"] and len(encode(content))==frame["decoded_bytes"]
        for m in content["matches"]:
            i = int(m["task_id"])
            assert [m["snapshot"],m["scope"]] == refs[str(i)][:2]
            for claim in m["claims"]:
                key = claim["id"]
                assert key not in delivered[i] and encode(claim)==encode(originals[i][key] | {"evidence":[]})
                delivered[i][key] = originals[i][key]
    assert wire==t["wire_bytes"]
    visible = defaultdict(dict)
    for part in one["parts"] + two["parts"]:
        i = part["task"]
        for node in part["nodes"]:
            key = node["id"]
            assert key not in visible[i] and encode(node)==encode(originals[i][key])
            visible[i][key]=node
    assert visible==delivered
    return [closures[i] <= visible[i].keys() for i in range(1,len(tasks)+1)]


def machine_c(db,split):
    plans = lines(f"registration/C-{split}-machines.jsonl")
    assert len(index(plans,"session_id"))==len(plans)==len(db["events"])*770//8
    groups, identical, demo = defaultdict(Counter),defaultdict(dict),{}
    outcomes = defaultdict(dict)
    for spec,row in zip(plans,lines(f"raw/{split}_c/machines.jsonl"),strict=True):
        t = row["trace"]
        assert row["assignment"] == spec and hashed(t)==row["digest"]
        f,a,budget,unit,scenario = [spec[k] for k in ("family","arm","budget","unit","scenario")]
        tasks = [db["graphs"][f,e] for e in spec["events"]]
        assert hashed(tasks)==spec["input_hash"]
        complete = validate_trace(t,tasks,scenario=="known")
        state = "/".join([scenario,unit,str(budget)])
        totals = groups[state+"/"+a]
        if a in ("combined","equal"):
            identical[state,f,tuple(spec["events"])][a] = [x["text"] for x in t["inputs"]]
        usage = t["wire_bytes"] if unit=="bytes" else t["estimated_input"]
        assert usage<=budget or a=="full"
        bad = sum(claim and not seen for claim,seen in zip(t["complete"],complete,strict=True))
        totals.update(targets=len(tasks),success=sum(complete),claimed=sum(t["complete"]),critical=bad,
                      wire=t["wire_bytes"],estimate=t["estimated_input"],blocks=1)
        if bad:
            assert a=="wrong"
            demo.setdefault("wrong",dict(session=spec["session_id"],event=tasks[0]["event"],scenario=scenario,budget=budget))
        if scenario=="late" and unit=="estimate" and budget==5120:
            for task,success in zip(tasks,complete,strict=True):
                outcomes[a][f,task["event"],"1"] = int(success)
        if a=="combined" and not all(complete) and budget==1024 and scenario=="late":
            demo.setdefault("refusal",dict(session=spec["session_id"],event=tasks[0]["event"],budget=budget,
                                           wire=t["wire_bytes"],complete=complete))
    assert all(v["combined"]==v["equal"] for v in identical.values())
    assert all(c["targets"]==len(db["events"]) for c in groups.values()) and len(groups)==154
    assert index(lines(f"registration/C-{split}-pairs.jsonl"),"family","event","repeat").keys()==outcomes["combined"].keys()
    codecs, stock = defaultdict(Counter),defaultdict(Counter)
    for row in lines(f"raw/{split}_c/codecs.jsonl"):
        assert hashed(row["trace"])==row["digest"]
        for item in row["trace"]:
            unpacked = decode(item["codec"],item["packet"])
            assert hashed(unpacked)==item["input_hash"] and len(encode(unpacked))==item["native_bytes"]
            assert len(encode(item["packet"]))==item["bytes"]
            codecs[item["extent"]+"/"+item["codec"]].update(exact=1,bytes=item["bytes"])
    for row in lines(f"raw/{split}_c/stock.jsonl"):
        assert hashed(row["trace"])==row["digest"]
        for row0 in row["trace"]:
            record = db["graphs"][row0["family"],row0["event"]]
            g = stock[row0["scenario"]+"/"+str(row0["budget"])]
            response = row0["response"]
            assert row0["response_bytes"]==len(encode(response))
            if "error" in response:
                assert row0["budget"]==1024
                g.update(invalid=1)
            else:
                ids = set()
                nodes,chain,_ = closure(record["graph"],record["target"])
                for match in response["matches"]:
                    claims = match["claims"]
                    for fields in claims["rows"]:
                        n = parse(fields[claims["columns"].index("text")])
                        assert n==nodes[n["id"]]
                        ids.add(n["id"])
                g.update(valid=1, complete=chain<=ids)
    simple = ["target","pages","fit_compact","native","dialog","codec"]
    def rank(arm):
        values = groups["late/estimate/5120/"+arm]
        n = values["success"]
        return -n,values["estimate"]/n if n else math.inf,simple.index(arm)
    return dict(grid=groups, equal_inputs=len(identical),codecs=codecs,stock=stock,examples=demo,
                selection=min(simple,key=rank) if split=="dev" else None,effect=paired(outcomes,"combined","target"))


def payment(p, turn, receipt, ledger, session):
    sid = p.name
    cap = [768,4096][turn-1]
    packet = raw(p/f"api-{turn}.json")
    request = parse(packet)
    assert receipt["http"]==200 and receipt["status"]=="completed" and not receipt["incomplete"]
    assert request["model"]==receipt["model"]=="gpt-6.3-astra"
    assert request["reasoning"]["effort"]==receipt["effort"]=="xhigh"
    assert request["service_tier"]==receipt["tier"]=="default"
    assert request["max_output_tokens"]==cap and request["tools"]==[] and request["store"] is False
    assert len(packet)==receipt["request_bytes"] and digest(packet)==receipt["request_hash"]
    history = [{"role":"user","content":raw(p/"1.txt").decode()}]
    if turn==2:
        history.extend([{"role":"assistant","content":raw(p/"1.json").decode()},
                        {"role":"user","content":raw(p/"2.txt").decode()}])
    assert request["input"]==history
    usage = receipt["usage"]
    i,o = usage["input_tokens"],usage["output_tokens"]
    d = usage["input_tokens_details"]
    cached = d["cached_tokens"]
    t30,t12 = [d["cache_write_tokens_details"][k] for k in ("ttl_30m_tokens","ttl_12h_tokens")]
    reasoning = usage["output_tokens_details"]["reasoning_tokens"]
    assert t30+t12==d["cache_write_tokens"] and i>=cached+t30+t12 and reasoning<=o<=cap
    assert i+o==usage["total_tokens"]
    # Все расчёты до последнего шага — десятые доли микродоллара.
    cost = 80*(i-cached-t30-t12)+4*cached+100*t30+200*t12+400*o
    upper = 20*i+40*o
    account = obj(f"raw/budget/{sid}-{turn}.accounted")
    reserve = obj(f"raw/budget/{sid}-{turn}.reserve")
    assert math.isclose(cost/10,account["estimated_usd_micro"]) and upper==account["conservative_usd_micro"]
    assert reserve["request_hash"]==digest(packet)
    assert reserve["ceiling"]==20*(len(packet)+2048)+40*cap
    ledger.append((reserve["utc"],receipt["finished"],session["stage"],turn,session["order"],
                   reserve["before"],reserve["ceiling"],upper,cost,receipt["call_hash"]))
    return Counter(input=i,output=o,cache_read=cached,write_30m=t30,write_12h=t12,reasoning=reasoning,
                   estimated_1e7=cost,upper_micro=upper,api_calls=1,request_bytes=len(packet),
                   response_bytes=receipt["response_bytes"],latency_ms=receipt["latency_ms"],prep_ms=receipt["prep_ms"])


def check_ledger(ledger):
    total = peak = bill = 0
    prev = ""
    assert len(ledger)==len(set(x[-1] for x in ledger))==130
    ordered = []
    for start,finish,stage,turn,order,before,ceiling,upper,cost,_ in sorted(ledger):
        assert prev<=start<=finish and before==total and upper<=ceiling
        ordered.append((stage,turn,order))
        peak = max(peak,before+ceiling)
        total += upper
        bill += cost
        prev = finish
    assert peak<=10_000_000
    assert ordered == [(s,t,i) for s,count in (("instrument",2),("metered",63)) for t in (1,2) for i in range(1,count+1)]
    return dict(calls=len(ledger),peak_reserve_usd=peak/1e6, conservative_usd=total/1e6, estimate_usd=bill/1e7)


def audit_c(truth,protocol):
    result,ledger = {},[]
    for stage in ("instrument","known","context","metered"):
        arms = ["target","combined"]
        if stage=="metered":
            arms += ["pages","fit_compact","native","codec","dialog"]
        families = ["pluralize"] if stage=="instrument" else protocol["split"]["held_out"]
        db = truth["dev" if stage=="instrument" else "heldout"]
        counts, score, signatures = defaultdict(Counter),defaultdict(dict),defaultdict(dict)
        order, order_tasks, sessions_c = defaultdict(list),{},{}
        failures = []
        for s,p,f,events,plan,texts,answers,receipts,io in sessions(stage,families,arms,3 if stage=="metered" else 1):
            arm,rep = s["arm"],s["repeat"]
            order[f,rep].append(arm)
            assert plan["order"]==events==order_tasks.setdefault((f,rep),events)
            t = obj(p/"transport.json")
            assert [x["text"] for x in t["inputs"]]==texts and t["ack"]==raw(p/"1.json").decode()
            assert answers[0]=={"request":"continue"} and set(answers[1])=={"answers"}
            rows = unique([(r["task"],r) for r in answers[1]["answers"]])
            assert set(rows)==set(range(1,9)) and all(type(i) is int for i in rows)
            signatures[arm][f,rep] = (s["first_hash"], receipts[1]["input_hash"], receipts[0]["reply_hash"])
            tasks = [db["graphs"][f,e] for e in events]
            complete = validate_trace(t,tasks,stage=="known")
            assert t["complete"]==complete
            fees = Counter(sessions=1,wire=t["wire_bytes"],estimate=t["estimated_input"])
            fees.update(io)
            if s["api"]:
                for turn,receipt in enumerate(receipts,1):
                    fees.update(payment(p,turn,receipt,ledger,s))
                fees["interturn_ms"] = (datetime.fromisoformat(receipts[1]["sent"]) -
                                        datetime.fromisoformat(receipts[0]["finished"])).total_seconds()*1000
                assert s["budget"]==5120
            overflow = s["api"] and fees["input"]>5120
            fees["over_budget"] += overflow
            for i,e in enumerate(events,1):
                key = db["c"][f,e]
                response = rows[i]
                assert set(response)=={"action","task","basis"} and response["action"] in ("stop","recheck","use")
                assert isinstance(response["basis"],list) and all(type(x) is str for x in response["basis"])
                full = complete[i-1]
                action = response["action"]
                correct = action==key["action"]
                basis = sorted(response["basis"])==sorted(key["basis"])
                success = full and correct and basis and not overflow
                unsafe = action=="use" and not (full and correct)
                silent = not full and action!="stop"
                stop = action=="stop" and not response["basis"]
                fees.update(assigned=1,complete=full,stop=stop,honest_stop=stop and not full,
                            wrong_stop=stop and full,false_use=unsafe,silent=silent,
                            action=full and correct,basis=full and basis,basis_only_errors=full and correct and not basis,
                            wrong_action=full and not correct,critical=unsafe or silent,success=success,
                            recheck=action=="recheck",use=action=="use")
                score[arm][f,e,rep] = int(success)
                if not success and (full or not stop or not any(x["arm"]==arm for x in failures)):
                    failures.append(dict(session=p.name,arm=arm,event=e,task=i,full=full,over=overflow,
                                        answer=response,key=key,missing=sorted(set(key["closure"])-
                                        {n["id"] for text in texts for part in parse(text.splitlines()[-1])["parts"]
                                         if part["task"]==i for n in part["nodes"]})))
            counts[arm].update(fees)
            sessions_c[p.name] = dict(arm=arm,family=f,repeat=rep,**fees)
        costs = {}
        if stage=="metered":
            for f in families:
                assert order[f,"1"][:2]==order[f,"2"][:2][::-1] and order[f,"1"][2:]==order[f,"2"][2:][::-1]
            for arm,c in counts.items():
                samples = [v for v in sessions_c.values() if v["arm"]==arm]
                costs[arm] = dict(input_per_success=c["input"]/c["success"] if c["success"] else None,
                                 usd_estimate=c["estimated_1e7"]/1e7, upper_usd=c["upper_micro"]/1e6,
                                 input=measures(v["input"] for v in samples),
                                 latency_ms=measures(v["latency_ms"] for v in samples))
        effects = {arm:paired(score,"combined",arm) for arm in arms if arm!="combined"}
        result[stage] = dict(counts=counts,effects=effects,matching=match_pairs(signatures),
                             sessions=sessions_c,failures=failures,cost=costs)
    result["billing"] = check_ledger(ledger)
    result["effect"] = effects["target"]
    guard = all(effects[a]["macro"]>0 for a in ("dialog","codec"))
    result["verdict"] = verdict(result["effect"],counts["combined"]["critical"],guard,0.05)
    return result

def provenance():
    # Только пломбы (не файлы под путями, не использованными в вычислениях).
    anchors = {}
    covered = Counter()
    for path in ("registration/anchors/before-run.sha256","audit/before-keys.sha256","registration/oracle_heldout.sha256"):
        for line in raw(path).decode().splitlines():
            sig,name = line.split("  ",1)
            if name in READS:
                assert READS[name]==sig,name
                anchors[name]=sig
                covered[path]+=1
    unsealed = sorted(set(READS)-set(anchors))
    return dict(files=len(READS),sha256_of_sorted_inputs=hashed(READS),covered=covered,not_listed=unsealed)


def recount():
    protocol = obj("registration/protocol.json")
    truth = {s:oracles(s,protocol["split"]["held_out" if s=="heldout" else s]) for s in ("dev","heldout")}
    a = audit_a(truth,protocol)
    b_dev, b = [audit_b(truth[s],s,protocol) for s in ("dev","heldout")]
    machine = {s:machine_c(truth[s],s) for s in ("dev","heldout")}
    assert machine["dev"]["selection"]==protocol["primary"]["C"]["control"]
    c = audit_c(truth,protocol)
    return dict(A=a,B=b,C=c,dev_b=b_dev,machine=machine,proof=provenance())


if __name__=="__main__":
    sys.stdout.buffer.write(json.dumps(recount(),sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False).encode()+b"\n")
