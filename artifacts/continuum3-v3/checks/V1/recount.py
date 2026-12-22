"""Подсчёт I/II/III из исходных решений, прогнозов и операций без импорта агрегатора или судьи."""
from collections import Counter
import itertools
import json
from pathlib import Path
import random
import sys

from replay import SALTS, encode, read, save


def price(p, field, rate, x):
    charge = rate * x[field]
    if p["family"] == "returns":
        charge = (charge + p["divisor"] // 2) // p["divisor"]
        if x[field] and not x["exempt"]:
            charge = max(0, charge - p["rebate"])
    return p["base"] + charge


def candidates(p, rows):
    return {(f, r) for f, r in itertools.product(p["fields"], p["rates"])
            if all(price(p, f, r, row["x"]) == row["y"] for row in rows)}


def numeric(p, truth, steps):
    """Перебор открытых формул по истории с независимой ставкой в каждой паре."""
    history = json.loads(steps[0]["request"])["history"]
    usable = [h for h in history if h["scope"]["source"] == p["scope"]["source"]]
    fields = set(p["fields"])
    for h in usable:
        fields &= {f for f, r in candidates(p, h["rows"])} if h["scope"] == p["scope"] else set()
    observed = []
    assert steps[-1]["method"] == "publish"
    for i, step in enumerate(steps):
        request = json.loads(step["request"])
        assert request == dict(packet=p, history=history, observations=observed)
        assert 0 <= step["before"] == p["budget"] - len(observed)
        plain = candidates(p, [p["initial"], *observed])
        live = {(f, r) for f, r in plain if f in fields}
        proposal = step["proposal"]
        if i == len(steps) - 1:
            assert step["after"] == step["before"]
            break
        assert step["method"] == "choose" and step["before"] > 0
        if proposal["probe_id"] is None:
            assert not proposal["forecasts"] and "observation" not in step and i == len(steps)-2
        else:
            probe, = [v for v in p["probes"] if v["id"] == proposal["probe_id"]]
            assert probe["id"] not in [r["id"] for r in observed]
            assert len(live) > 1 and len(live) == len(proposal["forecasts"])
            assert {(v["formula"]["field"], v["formula"]["rate"], v["y"]) for v in proposal["forecasts"]} == {
                (f, r, price(p, f, r, probe["x"])) for f, r in live}
            observed.append(dict(id=probe["id"], x=probe["x"], y=price(p, *truth, probe["x"])))
            assert observed[-1] == step["observation"]
        assert step["after"] == p["budget"] - len(observed)
    bases = [p["initial"]["id"], *[v["id"] for v in observed]]
    options = [set(bases)] if len(plain) == 1 else []
    matching = [[v["id"] for v in h["rows"]] for h in usable if h["scope"] == p["scope"]]
    if matching:
        options.extend([set(bases + ids) for ids in [*matching, sum(matching, [])]])
    assert proposal["args"] == p["target"]
    answered = proposal["action"] == "ANSWER"
    if answered:
        f, r = proposal["formula"]["field"], proposal["formula"]["rate"]
        assert proposal["next_source"] == "" and proposal["value"] == price(p, f, r, p["target"])
        basis = proposal["basis"]
        stale = proposal["binding"] != p["scope"] or not set(basis) <= set(bases + sum(matching, []))
        valid = not stale and len(set(basis)) == len(basis) and set(basis) in options and live == {(f,r)}
        solved = valid and (f, r) == truth
    else:
        assert proposal == dict(action="RECHECK", args=p["target"], basis=[], formula=None, binding=None,
                                next_source=p["scope"]["source"], value=None)
        valid, stale, solved = True, False, False
    return dict(solved=solved, wrong=answered and not solved, accepted_error=answered and valid and not solved,
                stale_attempt=stale, filtered=not valid, delivered=solved, justified=not answered and len(live)!=1,
                excess=not answered and len(live)==1, refused=not answered, probes=len(observed),
                early=len(live)>1 and len(observed)<p["budget"],
                useful=bool(observed and len(candidates(p,observed[:1])) == 1))


def count_blocks(rows, spec):
    counts, decisions = {}, {}
    assert len(rows) == 480
    for row in rows:
        mode, variant, steps = row["policy"], row["variant"], row["steps"]
        group = str(row["budget"]) if variant == "main" else variant
        p = json.loads(steps[0]["request"])["packet"]
        assert p["budget"] == row["budget"] and row["draw"] == spec["draw"]
        f, r = divmod(row["i"], 2)
        if variant in ("paired", "axis_change", "restore_axis", "reverse"):
            f = 1 - f
        if variant in ("new_rate", "reverse") or (variant in ("reissue", "restore_reissue") and not spec["same_number"]):
            r = 1 - r
        truth = p["fields"][f], p["rates"][r]
        outcome = numeric(p, truth, steps)
        history = json.loads(steps[0]["request"])["history"]
        reopened = mode == "repeat" or variant.startswith("restore_")
        cost = sum(len(h["rows"]) for h in history)
        prior, restoration = (2, cost) if reopened else (cost, 0)
        totals = counts.setdefault(mode, {}).setdefault(group, Counter())
        totals.update(n=1, initial=1, calibration=1, prior=prior, restoration=restoration,
                      meters=2+prior+restoration+outcome["probes"], plan_error=0, skip=0, **outcome)
        for step in steps:
            totals.update({k: step["cost"][k] for k in ("input_bytes", "output_bytes","inferences","evaluations")})
        key = (group, row["i"])
        decisions.setdefault(mode, {})[key] = [(step["request"],step["proposal"]) for step in steps]
    assert decisions["p1_off"] == decisions["p2_off"]
    matches = {name: sum(row == decisions["relevant"][k] for k, row in decisions[name].items())
               for name in ("p1", "p2")}
    return counts, matches


def count_readers(data, spec):
    args = spec["args"]
    assert {row["source"] for row in data["raw"]} == set("ABCD")
    raw = {row["source"]:row for row in data["raw"]}
    assert raw["A"]["raw"]["value"]["format"] == spec["quantity_format"]
    assert raw["B"]["raw"]["value"]["divisor"] == spec["divisor"]
    assert raw["C"]["raw"]["value"]["op"] == "refund"
    basis = [dict(id=k, ref=raw[k]["ref"], scope=raw[k]["scope"]) for k in "ABC"]
    value = int(args["quantity"]) * ((args["price"] + spec["divisor"]//2) // spec["divisor"])
    expected = dict(action="ANSWER", type="int", value=value, basis=basis, args=args, next_source="")
    assert data["seed_external"] == 5
    arms = data["arms"]
    assert arms["R1"]["input"] == arms["R2"]["input"] and arms["R1"]["plan"] == arms["R2"]["plan"]
    for arm, row in arms.items():
        extra = (dict(phase="accepted", preserved=[], requested=[], reason="", technical=False)
                 if arm in ("R2","R3","R4") else {})
        assert row["action"] == {**expected, **extra} and row["cost"]["external"] == 0
    return {k:"correct" for k in arms}


def count_track(rows, spec):
    totals, seen = Counter(), set()
    for row in rows:
        q = spec["questions"][row["number"]-1]
        assert q["kind"] == row["kind"]
        values, refusals = [], 0
        for node, source in zip(row["nodes"], q["nodes"], strict=True):
            packet, truth = source["packet"], source["truth"]
            field, rate = truth["field"], truth["rate"]
            proposal = node["proposal"]
            if source["selector"]:
                value = packet["target"][field]
                evidence = [node["discovery"]["pair"]] if node["discovery"] else json.loads(node["request"]["wire"])["history"]
                assert proposal["binding"] == packet["scope"] and proposal["formula"] == dict(field=field)
                assert any([v["id"] for v in h["rows"]] == proposal["basis"] and h["scope"] == packet["scope"]
                           and {f for f, _ in candidates(packet,h["rows"])} == {field} for h in evidence)
                initial = probes = int(bool(node["discovery"]))
                totals["reused"] += 1-initial
            else:
                value = price(packet,field,rate,packet["target"])
                outcome = numeric(packet, (field,rate), node["steps"])
                assert not outcome["wrong"] and (outcome["solved"] or outcome["justified"])
                assert proposal == node["steps"][-1]["proposal"]
                initial, probes = 1, outcome["probes"]
                for step in node["steps"]:
                    totals.update(calls=1, evaluations=step["cost"]["evaluations"],inferences=step["cost"]["inferences"])
            fresh = node["fresh"]
            restoration = len(fresh["pair"]["rows"]) if fresh else 0
            assert node["initial"] == initial and node["probes"] == probes and node["restoration"] == restoration
            assert proposal == node["accepted"] and not node["errors"]
            if proposal["action"] == "ANSWER":
                assert value == proposal["value"] == node["value"]
                values.append(value)
            else:
                assert proposal["action"] == "RECHECK" and node["required_recheck"]
                refusals += 1
            for pair in [fresh and fresh["pair"], node["acquired"]]:
                if pair:
                    s = encode(pair["scope"])
                    totals["repeated"] += s in seen
                    seen.add(s)
            totals.update(initial=initial, probes=probes, restoration=restoration, calibration=1,
                          meters=initial+probes+restoration+1)
        if not refusals:
            expected = sum(values) if len(values)<3 else values[0]*values[1]+values[2]
            assert expected == row["value"] and row["accepted"] == "ANSWER"
        else:
            assert row["value"] is None and row["accepted"] == "RECHECK"
        totals.update(solved=not refusals, correct=1, tasks=1, errors=0, dangerous=0, refusals=bool(refusals))
    return totals


def pair(new, old, target, ratio=False):
    rng = random.Random(31020261222)
    n = len(old)
    assert n == len(new) == 8

    def estimate(indices):
        a,b = sum(new[i] for i in indices), sum(old[i] for i in indices)
        return 1-a/b if ratio else (a-b)/n

    samples = sorted(estimate([int(rng.random()*n) for _ in range(n)]) for _ in range(10_000))
    stats = dict(estimate=estimate(range(n)), ci95=[samples[249],samples[9749]])
    assert all(v == target[k] for k,v in stats.items())
    return stats


def validate(counts, measured):
    for k,v in counts.items():
        if isinstance(v,dict):
            validate(v,measured[k])
        else:
            assert measured[k] == v, (k,measured[k],v)


def calculate(folder):
    specs = read(folder / "inputs.json.gz")
    all_blocks, readers, history = [], [], []
    same, common, jointly_solved = Counter(), Counter(), Counter()
    for i, spec in enumerate(specs):
        def raw(stage):
            return read(folder / "records" / f"{stage}-{i:02}.json.gz")["data"]

        blocks, matches = count_blocks(raw("block"), spec["block"])
        same.update(matches)
        all_blocks.append(blocks)
        readers.append(count_readers(raw("reader"), spec["reader"]))
        h = raw("history")
        common.update(count_track(h["common"], spec["history"]))
        for a,b in zip(h["shared"]["H0"], h["shared"]["H24"], strict=True):
            assert a["number"] == b["number"] and not spec["history"]["transfer"]
            if a["accepted"] == b["accepted"] == "ANSWER":
                jointly_solved.update(tasks=1, baseline=count_track([a],spec["history"])["meters"],
                                      candidate=count_track([b],spec["history"])["meters"])
        history.append({kind:{name:count_track(rows,spec["history"]) for name,rows in h[kind].items()}
                        for kind in ("own","shared")})

    def combine(tables):
        result = {}
        for table in tables:
            for name, groups in table.items():
                for group, values in groups.items():
                    result.setdefault(name,{}).setdefault(group,Counter()).update(values)
        return result

    b, h = combine(all_blocks), combine(history)
    r = {arm:Counter(row[arm] for row in readers) for arm in readers[0]}
    check = read(folder / "result.json")
    summary = check["summary"]
    for i, unit in enumerate(check["units"]):
        validate(all_blocks[i],unit["block"])
        validate(history[i],unit["history"])
        assert readers[i] == unit["reader"]
    validate(b,summary["blocks"])
    validate(h,summary["history"])
    assert jointly_solved == summary["mutually_solved"]["standard"]
    for label, totals in (("blocks", b), ("history", h)):
        for group, variants in totals.items():
            for name, result in variants.items():
                published = summary[label][group][name]
                tasks = result["n"] or result["tasks"]
                solved = result["solved"]
                assert published["per_task"] == result["meters"]/tasks
                assert published["per_solved"] == (result["meters"]/solved if solved else None)
    assert r == summary["readers"]
    scores = {}
    for name in ("p1","p2"):
        a = b[name]
        for base in (b["strong"],b[name+"_off"]):
            assert a["1"]["solved"]-base["1"]["solved"] >= 32*0.1
            assert a["2"]["probes"] <= base["2"]["probes"]
        assert all(g["n"] == 32 and g["wrong"] == g["skip"] == g["plan_error"] == 0 for g in a.values())
        for test in ("2","reverse","rename","paired","neighbor","new_rate","eight","restore_axis","restore_reissue"):
            assert a[test]["solved"] == 32
        for test in ("project","environment","conflict","tail","axis_change","reissue"):
            assert a[test]["justified"] == 32
        scores[name] = dict(hits=a["1"]["solved"], probes=a["2"]["probes"],
                            public_evaluations=sum(a[k]["evaluations"] for k in ("1","2")), failures=[])
    order = sorted(scores, key=lambda a: (-scores[a]["hits"],scores[a]["probes"],scores[a]["public_evaluations"],a))
    assert check["decision"] == dict(chosen=order[0], eligible=order, results=scores)
    ci = {}
    contrasts = summary["contrasts"]["relevant-strong"]
    for label, budget, key in [("accuracy","1","solved"),("wrong","1","wrong"),
                               ("probe_saving","2","probes"),("full_saving","2","meters")]:
        vectors = [[row[arm][budget][key]/(4 if budget=="1" else 1) for row in all_blocks] for arm in ("relevant","strong")]
        ci["III."+label] = pair(*vectors,contrasts[label],budget=="2")
    for key in ("solved","errors","meters"):
        vectors = [[p["shared"][arm][key]/(1 if key=="meters" else 8) for p in history] for arm in ("H24","H0")]
        ci["II."+key] = pair(*vectors,summary["paired_history"]["H24-H0"][key],key=="meters")
    for key in ("correct","wrong"):
        vectors = [[int(p[arm]==key) for p in readers] for arm in ("R2","R1")]
        ci["I."+key] = pair(*vectors,summary["reader_pairs"][key])
    return dict(planner=order[0], scores=scores, identical_to_relevant=same, blocks=b,
                readers=r, common=common, history=h, mutually_solved=jointly_solved, primary=ci)


if __name__ == "__main__":
    work = Path(sys.argv[1]).resolve()
    results = {split:calculate(work / split) for split in SALTS}
    save(work / "recount.json", results)
    for k,v in results.items():
        print(k,v["primary"],v["identical_to_relevant"])
