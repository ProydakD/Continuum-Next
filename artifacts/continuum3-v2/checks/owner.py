"""Независимый пересчёт координатора. Не запускает участников, Store, score или штатные метрики."""
from collections import Counter
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
RESULTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.continuum3_v2.worlds import generate

if not __debug__:
    raise RuntimeError("run without -O")


def raw(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def load(path):
    b = path.read_bytes()
    if path.suffix == ".gz":
        b = gzip.decompress(b)
    value = json.loads(b)
    assert raw(value) + b"\n" == b
    return value


# Независимая от публичного перечислителя и эталонной функции реализация по контракту.
OPS = {"quantity": ("text", "integer"), "rounding": ("ceil", "floor"),
       "routing": ("even", "third"), "picking": ("three", "five")}


def value(formula, x):
    field, flag, op = formula
    n = x[field]
    if op in ("integer", "text"):
        return f"{n} pcs" if x[flag] else str(n) if op == "text" else n
    if op in ("even", "third"):
        if x[flag]:
            return f"direct-{n}"
        return "AB"[int(n % (2 if op == "even" else 3) != 0)]
    if x[flag]:
        return n
    if op in ("ceil", "floor"):
        return 100 * (-(n // -100) if op == "ceil" else n // 100)
    return -(n // (-3 if op == "three" else -5))


def compatible(domain, rows):
    x = rows[0]["x"]
    numbers = [k for k, v in x.items() if type(v) is int]
    flags = [k for k, v in x.items() if type(v) is bool]
    return [h for h in product(numbers, flags, OPS[domain])
            if all(raw(value(h, r["x"])) == raw(r["y"]) for r in rows)]


def binding(obs):
    return {k: obs[k] for k in ("source", "version", "environment")}


def check_attempt(lab, episode):
    rows = episode["rows"]
    assert len(rows) == 4 and len({r["id"] for r in rows}) == 4
    assert all(binding(r) == binding(lab) for r in rows)
    assert rows[:2] == lab["initial"] and rows[3]["x"] == lab["calibration"]
    chosen, = [p for p in lab["probes"] if p["id"] == episode["commit"]["plan"]["probe_id"]]
    assert chosen["x"] == rows[2]["x"] and rows[2]["x"] != rows[3]["x"]
    hypotheses = compatible(lab["domain"], rows[:3])
    assert len(compatible(lab["domain"], rows[:2])) == 2
    assert hypotheses == compatible(lab["domain"], rows)
    assert (len(hypotheses) == 1) == (episode["outcome"] == "verified")
    if len(hypotheses) == 1:
        rule = episode["rule"]
        assert binding(rule) == binding(lab) and rule["basis"] == [r["id"] for r in rows]
        assert hypotheses[0] == tuple(rule["formula"][k] for k in ("field", "exception", "op"))
        assert raw(episode["forecast"]["proposal"]["forecast"]) == raw(rows[3]["y"])
    else:
        assert episode["rule"] is None
    return len(hypotheses) == 1


def check_reading(question, history, arm):
    """Только история и вопрос. Ищем вычислимые координаты, без подсказки готовыми правилами."""
    answer = arm["response"]["answer"]
    bindings, basis, missing, outputs = [], [], [], {}
    for entry in question["inputs"]:
        key, domain = binding(entry), entry["domain"]
        rows = [r for r in history if binding(r) == key]
        candidates = compatible(domain, rows) if rows else []
        if len(candidates) != 1:
            missing.append(entry["source"])
            continue
        bindings.append(key)
        basis.extend(r["id"] for r in rows)
        x = entry["x"] if "x" in entry else {k: question["document"][v] for k, v in entry["map"].items()}
        outputs[domain] = value(candidates[0], x)
    assert answer["bindings"] == bindings and sorted(answer["basis"]) == sorted(basis)
    if missing:
        assert answer["action"] == "RECHECK" and not answer["pair"] and answer["next_source"] in missing
    else:
        if question["task"] == "refund":
            outputs["rounding"] -= int(outputs["quantity"]) * question["fee"]
        if question["task"] == "return_route":
            outputs["picking"] *= question["tariff"][outputs["routing"]]
        pair = [outputs[entry["domain"]] for entry in question["inputs"]]
        correct, = [c["id"] for c in question["choices"] if raw(c["pair"]) == raw(pair)]
        assert answer["action"] == correct and raw(answer["pair"]) == raw(pair) and not answer["next_source"]
    assert arm["score"]["protocol_ok"] and arm["score"]["goal_ok"] == (not missing)
    return not missing


def check_panel(world, trace, panel):
    zero, one, two = trace["snapshots"]
    assert trace["neighbor"] == two and trace["changed"]["history"] == two["history"]
    outcomes = {}
    for arm, row in panel["readings"].items():
        task = {"transfer": "transfer", "neighbor": "neighbor", "changed": "changed",
                "recovery": "changed"}.get(arm, "base")
        state = {"A": zero, "zero": zero, "one": one, "recovery": trace["recovered"]}.get(arm, two)
        outcomes[arm] = check_reading(world["questions"][task], state["history"], row)
    return outcomes


def review(folder):
    parent = RESULTS / folder
    plan = load((RESULTS / ("selection" if folder == "composition" else folder)) / "plan.json")
    source = RESULTS / plan["split"]
    index = load(parent / "result.json")
    names = list(index["summary"])
    totals = {name: Counter() for name in names}
    subgroups = {name: Counter() for name in names}
    by_world = {name: [] for name in names}
    packets = 0
    for i, spec in enumerate(plan["worlds"]):
        world = generate(**spec["world"])
        assert sha256(raw(world)).hexdigest() == spec["commitment"]
        shared = load(source / f"w{i:03}-shared.json.gz")["result"]
        for name in names:
            record = load(parent / f"w{i:03}-{name}.json.gz")
            part = record["result"]
            trace = part["trajectory"]
            lab_ok = [check_attempt(lab, step) for lab, step in zip(
                [*world["labs"], world["replacement"]], [*trace["episodes"], trace["recovery"]], strict=True)]
            fixed = check_panel(world, shared, part["fixed"])
            own = check_panel(world, trace, part["own"])
            packets += len(fixed) + len(own)
            assert all(fixed[k] for k in ("B", "C", "D", "E", "neighbor", "transfer", "recovery", "identical"))
            assert own["C"] == all(lab_ok[:2])
            changed = world["changed_index"]
            keep = lab_ok[1 - changed]
            assert own["recovery"] == (keep and lab_ok[2])
            by_world[name].append(int(own["C"]))
            subgroups[name][world["family"]] += int(own["C"])
            subgroups[name][f"changed_{changed}"] += int(own["C"])
            reads = part["own"]["readings"]
            correct = reads["changed"]["response"]["answer"]["next_source"] == world["labs"][changed]["source"]
            totals[name].update(pairs=all(lab_ok[:2]), verified=sum(lab_ok[:2]), retained=keep,
                                changed=keep and correct, next_source=correct,
                                checks=sum(reads[k]["response"]["inferences"] for k in ("C", "changed", "recovery")))
    for name in names:
        stats = index["summary"][name]
        for field, n in totals[name].items():
            assert n == (stats["path"]["checks"] if field == "checks" else stats[field])
        assert sum(by_world[name]) == stats["own"]["goals"]["C"]
    return dict(packets=packets, counts=totals, grounded_C_by_stratum=subgroups, grounded_C=by_world)


if __name__ == "__main__":
    result = {k: review(k) for k in ("selection", "composition", "final")}
    path = Path(__file__).with_suffix(".json")
    if sys.argv[1:] == ["--write"]:
        with path.open("xb") as out:
            out.write(raw(result) + b"\n")
    assert result == load(path)
    print("Independently checked readings:", {k: v["packets"] for k, v in result.items()})
