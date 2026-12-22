"""Самостоятельная сверка записей gpt-6-luna; без импорта стенда и транспортов."""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "pilot"


def load(path):
    return json.loads((BASE / path).read_bytes())


def wire(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def pin(obj):
    return sha256(wire(obj).encode()).hexdigest()


def verify_inputs(packet):
    """До сравнения сверяем каждую карточку с демонстрацией, включая альтернативную среду."""
    measurements = {row["id"]: row for row in packet["measurements"]}
    rules = {row["id"]: row for row in packet["rules"]}
    assert len(measurements) == len(rules) == 6
    for rule in rules.values():
        mid, = rule["basis"]
        row = measurements[mid]
        assert row["scope"] == rule["scope"]
        args = row["args"]
        if rule["role"] == "A":
            expected = args["quantity"] if rule["format"] == "int" else str(args["quantity"])
        elif rule["role"] == "B":
            expected = int(Fraction(args["price"], rule["divisor"]) + Fraction(1, 2))
        else:
            a, b = [rules[key] for key in rule["parents"]]
            assert (a["role"], b["role"]) == ("A", "B")
            for key in ("project", "environment"):
                assert a["scope"][key] == b["scope"][key] == row["scope"][key]
            assert wire(args["formatted"]) == wire(measurements[a["basis"][0]]["value"])
            assert args["rounded"] == measurements[b["basis"][0]]["value"]
            expected = int(args["formatted"]) * args["rounded"]
        assert wire(row["value"]) == wire(expected)


def check(slot, proposal):
    packet = json.loads(slot["request"]["input"])
    verify_inputs(packet)
    refs, missing, rules = [], [], []
    for key, bind in zip("ABC", packet["requested"], strict=True):
        if key == "C" and missing:
            break
        matching = [r for r in packet["rules"] if r["scope"] == bind and r["role"] == key]
        if not matching:
            missing.append(bind["source"])
            continue
        r, = matching
        assert r["parents"] == ([x["id"] for x in rules] if key == "C" else [])
        sample, = [v for v in packet["measurements"] if v["scope"] == bind]
        assert r["basis"] == [sample["id"]]
        rules.append(r)
        refs.append(sample["id"])
    direct = slot["arm"] == "R1"
    required = dict(action="RECHECK" if missing else "ANSWER", ids=[r["id"] for r in rules],
                    args=packet["args"], bindings=[r["scope"] for r in rules], basis=sorted(refs),
                    next_source=missing[0] if missing else "")
    offered = dict(proposal, basis=sorted(proposal["basis"]))
    if direct:
        values = offered.pop("values")
    else:
        values = None
    plan_ok = wire(required) == wire(offered)
    if missing:
        valid = plan_ok and (not direct or values == [])
        return dict(plan_ok=plan_ok, category="selective_recheck" if valid else "invalid_recheck")
    if not plan_ok:
        return dict(plan_ok=False, category="invalid_recheck" if proposal["action"] == "RECHECK" else "rejected_answer")
    q, price = offered["args"]["quantity"], offered["args"]["price"]
    rounded = int(Fraction(price, rules[1]["divisor"]) + Fraction(1, 2))
    target = [str(q) if rules[0]["format"] == "str" else q, rounded, q * rounded]
    if not direct:
        return dict(plan_ok=True, category="solved", values=target)
    assert list(map(type, values)) == list(map(type, target))
    errors = [name for name, a, b in zip(("quantity", "rounding", "refund"), values, target) if a != b]
    return dict(plan_ok=True, category="accepted_wrong" if errors else "solved", supplied=values, values=target,
                errors=errors, sample_copied=int(values[0]) == 4 != q,
                inconsistent_product=values[-1] != int(values[0]) * values[1])


def main():
    plan, slots = load("plan.json"), load("slots.json")
    assert pin(slots) == plan["inputs"] and pin(plan) == load("intent.json")["plan"]
    rows, counts, usage = [], defaultdict(Counter), Counter()
    facts, observed = {}, {}
    for i, slot in enumerate(slots):
        assert slot["index"] == i and pin(slot["request"]) == plan["order"][i]["request"]
        key = slot["project"], slot["state"]
        assert facts.setdefault(key, slot["request"]["input"]) == slot["request"]["input"]
        receipt = load(f"external/slot-{i:02}.receipt")
        reservation = load(f"external/slot-{i:02}.reserve")
        decision = load(f"external/slot-{i:02}.json")
        assert pin(reservation) == receipt["reserve"] and pin(receipt) == decision["receipt"]
        assert pin(slot) == reservation["slot"] and decision["error"] is None
        r = receipt["result"]
        assert r["model"] == "gpt-6-luna" and r["status"] == "completed" and r["http_status"] == 200
        entry = check(slot, r["proposal"])
        assert entry["category"] == decision["assessment"]["category"]
        assert entry["plan_ok"] == decision["assessment"]["raw_choice_ok"]
        if slot["arm"] == "R2" and entry["category"] == "solved":
            assert wire(entry["values"]) == wire(decision["assessment"]["execution"])
        usage.update({k: r[k] for k in ("input_tokens", "output_tokens", "cached_tokens")})
        counts[slot["arm"] + "." + slot["state"]][entry["category"]] += 1
        rows.append(dict(index=i, **entry))
        observed[key, slot["arm"]] = r["proposal"]
    assert len(rows) == 48 and len(facts) == 24 and len(observed) == 48
    same_valid = 0
    for key in facts:
        if key[1] == "valid":
            a = dict(observed[key, "R1"])
            a.pop("values")
            b = observed[key, "R2"]
            if a["action"] == b["action"] == "ANSWER" and wire(a) == wire(b):
                same_valid += 1
    assert len(facts) == 24
    print(wire(dict(usage=usage, counts=counts, same_valid=same_valid, rows=rows,
                    consistent_rule_presentations=6 * len(rows), distinct_rule_facts=6 * len(facts)//2)))


if __name__ == "__main__":
    main()
