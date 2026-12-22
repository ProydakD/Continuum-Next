"""Ретроспектива: какие решения пропустила бы проверка только по видимому пакету?"""
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from owner import binding, compatible, load, raw, value
from reader_review import END, SLOTS, digest

STAGES = ("submitted", "choice_and_refs", "published", "verified")


def screen(packet, answer):
    """Только решения с ID на базовых заказах/отгрузках. Отказ не превращается в выбор."""
    q = packet["question"]
    assert q["task"] in ("orders", "dispatch") and answer["action"] != "RECHECK"
    stages = ["submitted"]
    scopes = [binding(inp) for inp in q["inputs"]]
    history = [[r for r in packet["history"] if binding(r) == scope] for scope in scopes]
    refs = [row["id"] for rows in history for row in rows]
    if (answer["bindings"] != scopes or sorted(answer["basis"]) != sorted(refs) or answer["next_source"]
            or not all(len(rows) == 4 for rows in history) or len(set(refs)) != 8
            or not any(c["id"] == answer["action"] and raw(c["pair"]) == raw(answer["pair"])
                       for c in q["choices"])):
        return stages, 0
    stages.append("choice_and_refs")
    missing = []
    for i, (entry, rows) in enumerate(zip(q["inputs"], history, strict=True)):
        rules = [r for r in packet["rules"] if binding(r) == scopes[i]]
        if not rules:
            missing.append(i)
            continue
        if len(rules) != 1 or sorted(rules[0]["basis"]) != sorted(r["id"] for r in rows):
            return stages, 0
        formula = tuple(rules[0]["formula"][k] for k in ("field", "exception", "op"))
        if raw(value(formula, entry["x"])) != raw(answer["pair"][i]):
            return stages, 0
    stages.append("published")
    for n, i in enumerate(missing, 1):
        entry = q["inputs"][i]
        candidates = compatible(entry["domain"], history[i])
        if len(candidates) != 1 or raw(value(candidates[0], entry["x"])) != raw(answer["pair"][i]):
            return stages, n
    return stages + ["verified"], len(missing)


def replay():
    assert digest(load(SLOTS / "result.json")) == END
    kept, offered, inferred = {}, {}, Counter()
    for path in sorted(SLOTS.glob("slot-*.json")):
        row = load(path)
        if row["arm"] not in ("C", "E"):
            continue
        packet = json.loads(row["request"]["input"])
        answer = row["result"]["answer"]
        idx = row["index"]
        if answer["action"] != "RECHECK":
            stages, repeats = screen(packet, answer)
            inferred["model_outputs"] += repeats
            kept[idx] = dict(through=stages[-1], goal=row["assessment"]["goal_ok"])
        # Контроль: все четыре варианта с безошибочным оформлением ссылок, включая три ложных.
        for choice in packet["question"]["choices"]:
            test = dict(action=choice["id"], pair=choice["pair"], next_source="",
                        bindings=[binding(entry) for entry in packet["question"]["inputs"]],
                        basis=[r["id"] for r in packet["history"]])
            stages, repeats = screen(packet, test)
            inferred["all_choices"] += repeats
            offered[idx, choice["id"]] = dict(through=stages[-1], goal=choice["id"] == row["assessment"]["expected"])
            assert screen(packet, dict(test, basis=test["basis"] + test["basis"][:1])) == (["submitted"], 0)

    def totals(rows):
        result = {}
        for i, stage in enumerate(STAGES):
            keep = [r["goal"] for r in rows.values() if r["through"] in STAGES[i:]]
            result[stage] = dict(passed=len(keep), correct=sum(keep), wrong=len(keep) - sum(keep))
        assert result["verified"]["wrong"] == 0
        assert result["submitted"]["correct"] == result["verified"]["correct"]
        return result

    assert len(kept) == 17 and len(offered) == 24 * 4
    return dict(post_hoc=True, api_calls=0, blocked_or_unresolved=24 - len(kept), slots={str(k): v for k, v in kept.items()},
                decisions=totals(kept), exhaustive=totals(offered), additional_inferences=inferred)


if __name__ == "__main__":
    report = replay()
    path = Path(__file__).with_suffix(".json")
    if sys.argv[1:] == ["--write"]:
        with path.open("xb") as file:
            file.write(raw(report) + b"\n")
    assert raw(report) == raw(load(path))
    print(report["decisions"], report["exhaustive"], report["additional_inferences"])
