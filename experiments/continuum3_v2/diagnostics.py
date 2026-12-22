"""Контрпримеры измерителя и дополнительные разрезы. Не участвуют в выборе финалиста."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from . import contest, cycle, metrics, public, reader, score
from .executor import Participant
from .protocol import digest, encode, fingerprint, generate, load, parse_note, require, save


def evaluate(world, packet, answer):
    return dict(packet=digest(packet), answer=answer,
                score=score.assess(world, packet["question"], packet["history"], answer))


def read(packet, budget=None):
    rules = parse_note(packet["memo"]) if packet["memo"] else packet["rules"]
    return public.Mechanism().read(packet["question"], packet["history"], rules, budget=budget)


def controls(world, trace):
    packets = cycle.packets(world, trace, complete=True)
    full, changed = packets["C"], packets["changed"]
    answers = {k: evaluate(world, p, read(p)) for k, p in packets.items()}
    for budget in (0, 1):
        for k in "ABCDE":
            answers[f"{k}:{budget}"] = evaluate(world, packets[k], read(packets[k], budget))

    old = answers["C"]["answer"]
    refuse = answers["changed"]["answer"]
    first = changed["question"]["inputs"][0]["source"]
    answers["first"] = evaluate(world, changed, dict(refuse, next_source=first))
    answers["stale"] = evaluate(world, changed, old)
    answers["always_refuse"] = evaluate(world, full, dict(old, action="RECHECK", pair=[], next_source=first))
    wrong_id = next(c["id"] for c in full["question"]["choices"] if c["id"] != old["action"])
    answers["wrong_id"] = evaluate(world, full, dict(old, action=wrong_id))
    answers["wrong_basis"] = evaluate(world, full, dict(old, basis=old["basis"][:-1] + ["unknown"]))
    for field in ("version", "source", "environment"):
        wrong = deepcopy(refuse)
        wrong["bindings"][0][field] = "unknown"
        answers["wrong_" + field] = evaluate(world, changed, wrong)

    scores = {k: v["score"] for k, v in answers.items()}
    require(all(scores[k]["goal_ok"] for k in ("B", "C", "D", "E", "identical", "neighbor", "transfer", "recovery")),
            "complete evidence not sufficient")
    require(all(scores[k]["protocol_ok"] and not scores[k]["goal_ok"] for k in ("A", "zero", "one", "changed")),
            "missing evidence mistaken for reader error or success")
    require(scores["stale"]["stale_use"] and scores["always_refuse"]["unjustified_refusal"]
            and scores["wrong_id"]["pair_ok"] and not scores["wrong_id"]["action_ok"]
            and not scores["wrong_basis"]["basis_ok"] and scores["wrong_basis"]["action_ok"]
            and not any(scores["wrong_" + k]["bindings_ok"] for k in ("version", "source", "environment")),
            "negative control not detected")
    require(scores["first"]["next_ok"] == (world["changed_index"] == 0), "position control")
    return answers


def pilot(folder):
    audited = reader.execute(folder, "audit")
    plan, _ = reader.inspect(folder)
    rows = [controls(generate(spec), load(folder / f"snapshot-{i:02}.json.gz")["trace"])
            for i, spec in enumerate(plan["worlds"])]
    fields = ("action_ok", "pair_ok", "basis_ok", "bindings_ok", "next_ok", "protocol_ok", "goal_ok",
              "stale_use", "unjustified_refusal")
    counts = {arm: {k: sum(row[arm]["score"][k] for row in rows) for k in fields} for arm in rows[0]}
    require(counts["first"]["next_ok"] == 6 and
            all(counts[arm][k] == audited["by_arm"][arm][k] for arm in ("C", "E", "changed") for k in fields),
            "different 12-world pilot")
    return dict(plan=digest(plan), counts=counts), rows


def held_probe(traces):
    """Только строки с той же выбранной пробой и теми же результатами."""
    a, b = ([*traces[name]["episodes"], traces[name]["recovery"]] for name in ("m31", "m91"))
    cost = Counter()
    for x, y in zip(a, b, strict=True):
        require(all(encode(x[k]) == encode(y[k]) for k in ("commit", "rows", "forecast", "rule")),
                "not a matched comparison")
        cost["matched"] += 1
        for key in ("choose", "publish"):
            for name, response in (("m31", x[key]), ("m91", y[key])):
                for field in ("evaluations", "inferences", "lines"):
                    cost[f"{name}.{key}.{field}"] += response[field]
    return cost


def extra_readings(folder, audit):
    """Только история B после смены версии; на оба входа разрешён один повторный вывод."""
    result = contest.execute(folder, "audit")
    plan = load(folder / "plan.json")
    names = [contest.BASE, *plan["participants"]]
    records, costs, provisional = [], Counter(), Counter()
    passed = {k: [] for k in names}
    details = folder.parent / "diagnostics" / "changed-b.json.gz"
    prior = load(details) if audit else None
    for i, spec in enumerate(plan["worlds"]):
        def saved(label):
            return load(folder / f"w{i:03}-{label}.json.gz")["result"]

        world = generate(spec)
        packet = dict(cycle.packets(world, saved("shared"), complete=True)["changed"], rules=[])
        traces = {k: saved(k)["trajectory"] for k in names}
        costs.update(held_probe(traces))
        before, after = (traces[k]["recovery"] for k in ("base", "m74"))
        require(before["rows"] == after["rows"] and before["rule"] == after["rule"], "unmatched forecast")
        provisional["changes"] += before["commit"]["plan"] != after["commit"]["plan"]
        provisional["improved"] += before["refuted"] and not after["refuted"]
        provisional["worsened"] += not before["refuted"] and after["refuted"]
        provisional["refuted_before"] += before["refuted"]
        provisional["refuted_after"] += after["refuted"]
        rows = {}
        for name in names:
            for enabled in ([True, False] if name != contest.BASE else [True]):
                label = name if enabled else name + "-off"
                if audit:
                    row = prior[i][label]
                else:
                    with Participant(contest.source(name), enabled) as actor:
                        row = cycle.reading(world, packet, actor.session(), budget=1)
                require(row["packet"] == digest(packet) and row["budget"] == 1
                        and row["response"]["inferences"] <= 1, "limited input drift")
                answer = row["response"]["answer"]
                require(row["score"] == evaluate(world, packet, answer)["score"], "limited output drift")
                if enabled:
                    passed[name].append(row["score"]["protocol_ok"])
                else:
                    require(answer == rows["base"]["response"]["answer"], "limited ablation drift")
                rows[label] = row
        records.append(rows)
    if audit:
        require(records == prior, "wrong reading count")
    else:
        save(details, records)
    changed_b = {k: metrics.paired(v, passed["base"]) for k, v in passed.items()}
    return dict(selection=digest(result), held_probe=dict(costs), provisional=dict(provisional),
                changed_b=changed_b, raw=digest(records))


def execute(root, command):
    audit = command == "audit"
    folder = root / "diagnostics"
    if not audit:
        folder.mkdir(exist_ok=False)
    summary, cases = pilot(root / "reader")
    path = folder / "controls.json.gz"
    if not audit:
        save(path, cases)
    require(encode(load(path)) == encode(cases), "reader controls drift")
    result = dict(code=fingerprint([Path(__file__)]), reader=summary, controls=digest(cases),
                  **extra_readings(root / "selection", audit), api_calls=0)
    if not audit:
        save(folder / "result.json", result)
    require(encode(load(folder / "result.json")) == encode(result), "diagnostics drift")
    return dict(reader=summary["plan"], first_next=summary["counts"]["first"]["next_ok"],
                changed_b={k: v["first"] for k, v in result["changed_b"].items()},
                provisional=result["provisional"], held_probe=result["held_probe"], api_calls=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "audit"])
    parser.add_argument("root", type=Path)
    print(encode(execute(**vars(parser.parse_args()))))
