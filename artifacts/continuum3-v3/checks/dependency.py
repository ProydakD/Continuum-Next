"""Минимальные факты для уже показанного составного документа. Нет нового ответа участника."""
from collections import Counter
import itertools
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(HERE / "V1"))
from recount import candidates
from replay import encode, read, save, sha


def composite(values):
    if len(values) == 3:
        a, b, c = values
        return a*b + c
    a, b, c, d = values
    return a*c + b*d


def cost(node):
    return sum(node[k] for k in ("initial", "probes", "calibration", "restoration"))


def trace_case(spec, session):
    packet, = [q for q in spec["questions"] if q["kind"] == "compose"]
    strong, rich = [next(row for row in session["shared"][arm] if row["kind"] == "compose")
                    for arm in ("H0", "H24")]
    assert strong["solved"] and rich["solved"] and strong["value"] == rich["value"]
    assert strong["number"] == rich["number"] == packet["number"]
    assert strong["graph"] == rich["graph"] == packet["graph"]
    assert len(packet["nodes"]) == 3 + int(spec["transfer"])
    sources, components, outcomes = [], [], []
    for i, (q, cold, warm) in enumerate(zip(packet["nodes"], strong["nodes"], rich["nodes"], strict=True)):
        assert warm["value"] == cold["value"]
        if not q["selector"]:
            assert i == len(packet["nodes"])-1
            components.append(warm["value"])
            outcomes.append([warm["value"]])
            continue
        p = q["packet"]
        paid = cold["discovery"]["pair"]
        assert warm["discovery"] is None and cost(cold) == 3 and cost(warm) == 1
        left, right = [json.loads(row["request"]["wire"]) for row in (cold, warm)]
        assert encode(left["document"]) == encode(right["document"]) and not left["history"]
        assert "initial" not in right["document"] and "probes" not in right["document"]
        match, = [h for h in right["history"] if h["scope"] == p["scope"]]
        (number, index), = q["exact_scope"]
        origin = session["common"][number-1]["nodes"][index]["acquired"]
        assert encode(origin) == encode(match)
        assert [r["id"] for r in origin["rows"]] == warm["proposal"]["basis"]
        proved, = {f for f, r in candidates(p, origin["rows"])}
        assert {f for f, r in candidates(p, paid["rows"])} == {proved}
        assert warm["value"] == p["target"][proved]
        alternatives = [p["target"][field] for field in p["fields"]]
        assert len(set(alternatives)) == 2
        components.append(warm["value"])
        outcomes.append(alternatives)
        sources.append(dict(episode=number, node=index, field=proved, possibilities=alternatives,
                            ids=warm["proposal"]["basis"]))
    assert len(sources) >= 2 and sources[1]["episode"] - sources[0]["episode"] >= 2
    assert rich["value"] == composite(components)
    for i, s in enumerate(sources):
        changed = list(components)
        changed[i], = [v for v in s["possibilities"] if v != components[i]]
        s["countervalue"] = composite(changed)
        assert s["countervalue"] != rich["value"]
    return dict(number=packet["number"], transfer=spec["transfer"], graph=packet["graph"],
                operands=components, answer=rich["value"], sources=sources,
                outcomes_without_selectors=sorted({composite(v) for v in itertools.product(*outcomes)}),
                total_cold=sum(map(cost, strong["nodes"])), total_warm=sum(map(cost, rich["nodes"])),
                fresh_selector_meters_avoided=2*len(sources))


def main(name):
    if name not in ("open", "selection", "final") or not __debug__:
        raise ValueError("use a sealed series without -O")
    root = BASE / name
    plan = read(root / "plan.json")
    report = read(root / "result.json")
    inputs = read(root / "inputs.json.gz")
    assert report["pin"] == sha(encode(plan)) and plan["input_hash"] == sha(encode(inputs))
    rows, counts = [], Counter()
    for i, unit in enumerate(inputs):
        path = root / "records" / f"history-{i:02}.json.gz"
        assert sha(path.read_bytes()) == report["units"][i]["metrics"]["history"]["sha256"]
        result = trace_case(unit["history"], read(path)["data"])
        rows.append(dict(index=i, **result))
        counts.update(projects=1, four=int(result["transfer"]), deletions=len(result["sources"]),
                      selector_saving=result["fresh_selector_meters_avoided"])
    result = dict(pin=report["pin"], counts=counts, cases=rows)
    dest = HERE / f"dependencies-{name}.json"
    if not dest.exists():
        save(dest, result)
    assert read(dest) == result
    print(encode(counts).decode())


if __name__ == "__main__":
    main(sys.argv[1])
