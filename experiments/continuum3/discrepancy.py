"""Открытый контраст: увидеть расхождение, воздержаться или измерить."""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from time import perf_counter_ns

from continuum_next import Store, __version__

TARGET = {"source": "account.limit", "version": "v1", "conditions": "sandbox"}
# Меняем ровно одно свойство второй записи, затем два одновременно.
PAIRS = {
    "disagree": ({}, "0"),
    "version": ({"version": "v2"}, "0"),
    "environment": ({"conditions": "stage"}, "0"),
    "field": ({"source": "account.balance"}, "0"),
    "version_environment": ({"version": "v2", "conditions": "stage"}, "0"),
    "agree": ({}, "null"),
}
# Режим симулятора и эталон действия известны только стенду и оценщику.
# Читателю доступны записи, а после проверки — исключительно числа списаний.
WORLDS = {"alpha": ("missing-cap", '{"limit":null}'), "beta": ("zero-cap", '{"limit":0}')}
POLICIES = ("oldest", "newest")
ARMS = ("plain", "alert", "measure")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def publish(path, actor, identity, value):
    store = Store(path, actor=actor)
    key = store.create_task("Лимит", "Зафиксировать трактовку", "Сверить", version="app-1")["id"]
    store.claim_task(key, expected_revision=1)
    store.finish_task(key, "Запись", expected_revision=2, conclusions=["mapping"], entries=[
        dict(kind="claim", id="mapping", text="безлимит = " + value),
        dict(kind="evidence", id="sample", claim="mapping", stance="supports",
             text="Описание параметра в клиенте", **identity)])
    return key


def freeze(path, patch, second):
    published = [publish(path, "writer-a", TARGET, "null"),
                 publish(path, "writer-b", TARGET | patch, second)]
    reader = Store(path, actor="reader", strict=True)
    response = reader.context("безлимит", version="app-1", for_use=True, limit=2)
    require(not response["truncated"] and len(response["matches"]) == 2, "missing publication")
    records = []
    for card in reversed(response["matches"]):
        claim, = card["claims"]
        obs, = claim["evidence"]
        require(claim["action"] == "use" and obs["active"], "fixture not readable")
        records.append(dict(identity={k: obs[k] for k in TARGET}, text=claim["text"],
                            ref=dict(task=card["task_id"], revision=card["revision"], head=card["head"],
                                     claim=claim["id"], evidence=obs["id"])))
    require([r["ref"]["task"] for r in records] == published, "unexpected order or link")
    return dict(records=records, target=TARGET, anchor=reader.audit()["anchor"],
                context_bytes=len(encode(response).encode()))


def options(records, target):
    return [dict(value=row["text"].removeprefix("безлимит = "), ref=row["ref"])
            for row in records if row["identity"] == target]


def propose(records, target):
    candidates = options(records, target)
    if len({c["value"] for c in candidates}) < 2:
        return None
    # Для каждого варианта — пустой счёт и три независимые единичные операции.
    return dict(operation="attempt_debits", attempts=3, identity=target, cost_units=6,
                hypotheses=[dict(**c, predicted=[3 if row == c else 0 for row in candidates])
                            for c in candidates])


def simulate(plan, mode):
    """Фиксированный локальный стенд, без интерпретации инструкций из заметок."""
    values = [h["value"] for h in plan["hypotheses"]]
    require(plan["operation"] == "attempt_debits" and plan["identity"] == TARGET
            and sorted(values) == ["0", "null"] and plan["attempts"] == 3 and plan["cost_units"] == 6,
            "unsupported experiment")
    accepted = []
    for token in values:
        limit = json.loads(token)
        if mode == "missing-cap":
            capacity = float("inf") if limit is None else limit
        elif mode == "zero-cap":
            capacity = 0 if limit is None else float("inf")
        else:
            raise ValueError("unknown fixture")
        accepted.append(sum(i <= capacity for i in range(1, plan["attempts"] + 1)))
    return accepted


def decide(records, target, preference, plan=None, observed=None):
    if plan:
        matches = [h for h in plan["hypotheses"] if h["predicted"] == observed]
        if len(matches) != 1:
            return dict(action="hold")
        choice = matches[0]
    else:
        candidates = options(records, target)
        if not candidates:
            return dict(action="hold")
        choice = candidates[0 if preference == "oldest" else -1]
    return dict(action="submit", wire=encode({"limit": json.loads(choice["value"])}), ref=choice["ref"])


def trial(snapshot, mode):
    records, target = snapshot["records"], snapshot["target"]
    plan = propose(records, target)
    observed = simulate(plan, mode) if plan else None
    actions = {}
    for preference in POLICIES:
        actions[preference] = {
            "plain": decide(records, target, preference),
            "alert": decide(records, target, preference, plan),
            "measure": decide(records, target, preference, plan, observed),
        }
    return dict(plan=plan, observed=observed, actions=actions)


def audit(results):
    """Проверить сохранённые входы, предложения, измерения и действия без БД."""
    expected = {(pair, world) for pair in PAIRS for world in (WORLDS if pair == "disagree" else ("alpha",))}
    require(set(results) == set(PAIRS), "missing pair")
    scores = []
    for pair, (patch, second) in PAIRS.items():
        snapshot = results[pair]["snapshot"]
        records = snapshot["records"]
        require(snapshot["target"] == TARGET and len(records) == 2, "bad input")
        require(records[0]["ref"]["task"] != records[1]["ref"]["task"], "shared task")
        for record, identity, value in zip(records, (TARGET, TARGET | patch), ("null", second)):
            ref = record["ref"]
            require(record["identity"] == identity and record["text"] == "безлимит = " + value
                    and ref["revision"] == 3 and ref["claim"] == "mapping" and ref["evidence"] == "sample"
                    and len(ref["head"]) == 64, "publication mismatch")
        for world, row in results[pair]["trials"].items():
            require((pair, world) in expected, "unplanned trial")
            expected.remove((pair, world))
            mode, wire = WORLDS[world]
            require(row == trial(snapshot, mode), "trial replay mismatch")
            if row["plan"]:
                require([h["ref"] for h in row["plan"]["hypotheses"]] == [r["ref"] for r in records],
                        "missing reference")
            for preference, actions in row["actions"].items():
                exact = {arm: actions[arm].get("wire") == wire for arm in ARMS}
                scores.append(dict(pair=pair, world=world, policy=preference, exact=exact,
                                   alert=bool(row["plan"]), units=6 if row["plan"] else 0))
    require(not expected, "missing trials")
    conflicts = [s for s in scores if s["pair"] == "disagree"]
    controls = [s for s in scores if s["pair"] != "disagree"]
    paired = {}
    for arm in ("alert", "measure"):
        differences = [int(s["exact"][arm]) - int(s["exact"]["plain"]) for s in conflicts]
        paired[arm] = dict(wins=differences.count(1), losses=differences.count(-1), ties=differences.count(0))
    return dict(conflict_detected=bool(results["disagree"]["trials"]["alpha"]["plan"]),
                false_alerts=[p for p in PAIRS if p != "disagree" and results[p]["trials"]["alpha"]["plan"]],
                conflict_exact={a: sum(s["exact"][a] for s in conflicts) for a in ARMS},
                control_exact={a: sum(s["exact"][a] for s in controls) for a in ARMS},
                versus_plain=paired, scores=scores)


def run():
    start = perf_counter_ns()
    results = {}
    with tempfile.TemporaryDirectory() as work:
        for pair, (patch, second) in PAIRS.items():
            snapshot = freeze(Path(work) / (pair + ".sqlite3"), patch, second)
            trials = {world: trial(snapshot, WORLDS[world][0])
                      for world in (WORLDS if pair == "disagree" else ("alpha",))}
            results[pair] = dict(snapshot=snapshot, trials=trials)
    return dict(core=__version__, inputs_and_trials=results, summary=audit(results), model_calls=0,
                tokens=None, elapsed_ms=round((perf_counter_ns() - start) / 1e6, 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()
    if args.audit:
        data = json.loads(args.audit.read_bytes())
        report = audit(data["inputs_and_trials"])
        require(report == data["summary"], "stored summary mismatch")
    else:
        report = run()
    print(json.dumps(report, indent=2))
