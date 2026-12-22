"""Прослеживаемый пример: один тариф партии, два документа возврата и смена округления."""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from continuum_next import Store

from . import blocks, readers
from .codec import digest, require, wire
from .e import execute, refund_plan
from .g.generator import block
from .m.adapter import Graph, append_pair, check_receipt, read_pairs, receipt
from .participant import worker

BRANCHES = ("none", "note", "plan", "no_history", "no_exec", "no_choice", "all_off")
SEED = 2012312


def _publish(store, world, trial):
    require(trial["assessment"]["released"], "no justified tariff")
    steps = trial["steps"]
    proposal = steps[-1]["proposal"]
    packet = world["packet"]
    scope = packet["scope"]
    t = store.create_task("Тариф одной партии", "Один заказ", "Зафиксировать выбор", version="batch-1")
    tx = store.claim_task(t["id"], expected_revision=t["revision"])
    raw = [packet["initial"]]
    for step in steps[:-1]:
        tx = store.checkpoint_task(t["id"], "Прибор", wire(step["proposal"]),
                                   expected_revision=tx["revision"], release=False)
        if "observation" in step:
            raw.append(step["observation"])
    tx = store.checkpoint_task(t["id"], "Калибровка", wire(proposal),
                               expected_revision=tx["revision"], release=False)
    raw.append(world["calibration"])
    terms = dict(source=scope["source"], conditions=scope["environment"], version=scope["version"])
    entries = []
    for i, row in enumerate(raw):
        entries.extend([dict(kind="claim", id=f"sample.{i}", text=row["id"]),
                        dict(kind="evidence", id=f"obs.{i}", claim=f"sample.{i}", stance="supports",
                             text=wire(row), **terms)])
    proof = dict(formula=proposal["formula"], scope=scope, basis=[r["id"] for r in raw])
    entries.extend([dict(kind="claim", id="K", requires=[f"sample.{i}" for i in range(len(raw))], text=wire(proof)),
                    dict(kind="evidence", id="proof", claim="K", stance="supports",
                         text=digest(trial["assessment"]), **terms)])
    store.finish_task(t["id"], "Проверено", entries=entries, conclusions=["K"], expected_revision=tx["revision"])
    rule = store.publish_rule("K", wire(proof), kind="business", scope=scope["project"],
                              project_version="batch-1", reason="Только эта партия", origin_task=t["id"],
                              origin_evidence="proof", expected_revision=0, **terms)
    return dict(id=rule["id"], head=rule["head"], revision=rule["revision"], origin=t["id"], proof=proof)


def _tariff(path, binding):
    reader = Store(path, actor="reader", strict=True, create=False)
    scope = binding["proof"]["scope"]
    view = reader.project_rules(key="K", conditions=scope["environment"], version="batch-1")
    row, = view["rules"]
    context = reader.context(task_id=binding["id"], conditions=scope["environment"], version="batch-1",
                             for_use=True, max_bytes=65536, limit=10)
    card, = [c for c in context["matches"] if c["task_id"] == binding["id"]]
    claim, = [c for c in card["claims"] if c["id"] == "rule"]
    require(not context["truncated"] and row["usable"] and claim["action"] == "use"
            and row["head"] == binding["head"] and row["id"] == binding["id"]
            and row["revision"] == binding["revision"] and row["origin"]["task_id"] == binding["origin"]
            and row["text"] == claim["text"] == wire(binding["proof"])
            and row["scope"] == scope["project"] and row["source"] == scope["source"]
            and row["version"] == scope["version"], "tariff no longer usable")
    return json.loads(claim["text"])["formula"]


def _price(root, world, policy, remember, note):
    root.mkdir()
    ledger = Store(root / "batch.sqlite3", strict=True, actor="author")
    inputs = dict(world)
    if remember:
        ref = append_pair(ledger, world["history"][0])
        inputs["history"] = read_pairs(Store(ledger.path, strict=True, create=False), [ref], through_seq=ref["seq"])
        if note:
            inputs["history"] = readers.read_note(readers.note({"history": inputs["history"]}))["history"]
    else:
        inputs["history"] = []
    with worker(policy if policy in ("p1", "p2") else None) as call:
        result = blocks.interact(call, inputs, policy, 0, "main")
    ref = _publish(ledger, world, result)
    return ledger.path, dict(trial=result, rule=ref, receipt=receipt(ledger))


def _doc(graph, path, binding, doc, use_exec):
    rule = _tariff(path, binding)
    snapshot = readers.fresh_snapshot(graph.root)
    args = {"quantity": str(doc[rule["field"]]), "price": rule["rate"]}
    selected = refund_plan(snapshot, args=args)
    if use_exec:
        result = execute(selected, graph.snapshot, expected_args=args)
    else:
        require(graph.fresh(snapshot), "stale manual plan")
        result = readers._hand(selected, snapshot)
        require(graph.fresh(snapshot), "stale manual action")
    require(_tariff(path, binding) == rule, "K changed during execution")
    return dict(document=doc, plan=selected, k=binding, action=result)


def _branch(root, world, branch, planner):
    started = perf_counter_ns()
    remember = branch not in ("none", "no_history", "all_off")
    use_exec = branch not in ("none", "no_exec", "all_off", "note")
    policy = "strong" if branch in ("none", "all_off", "no_choice") else planner
    if branch == "note":
        policy = "relevant"
    graph = Graph(root / "order")
    graph.seed(quantity_format="str", divisor=3)
    path, price = _price(root / "first", world, policy, remember, branch == "note")
    first = _doc(graph, path, price["rule"], world["packet"]["target"], use_exec)
    graph.change("B", {"divisor": 4})
    frozen = graph.snapshot()
    if use_exec:
        rejection = execute(first["plan"], graph.snapshot)
    else:
        live = [k for k in "ABC" if frozen["nodes"][k]["action"] == "use"]
        stale = [k for k in "AB" if k not in live]
        rejection = dict(action="RECHECK" if stale else "ANSWER", requested=stale, basis=[],
                         preserved=[r for r in first["plan"]["basis"] if r["id"] in live])
    receipts = []
    quotes = [price]
    if remember:
        graph.recover()
    else:
        receipts.append(receipt(graph.open()))
        graph = Graph(root / "new")
        graph.seed(quantity_format="str", divisor=4)
        path, price = _price(root / "second", world, policy, False, False)
        quotes.append(price)
    second = _doc(graph, path, price["rule"], {"weight": 4, "volume": 11}, use_exec)
    receipts.append(receipt(graph.open()))
    cost = dict(past=2, seed=5, current_initial=len(quotes),
                probes=sum(q["trial"]["assessment"]["n_probes"] for q in quotes),
                calibration=len(quotes), restore=2 if remember else 5)
    return dict(policy=policy, first=first, blocked=rejection, frozen=frozen, second=second,
                ledger=receipts, quotes=quotes, cost=cost, total=sum(cost.values()),
                ns=perf_counter_ns()-started, remember=remember, use_exec=use_exec)


def run(planner):
    # Отдельный заранее выбранный иллюстративный случай, не часть 24 контролей.
    world = block(SEED, "shipping", 2)[2]
    with TemporaryDirectory() as tmp:
        result = {k: _branch(Path(tmp) / k, world, k, planner) for k in BRANCHES}
    data = dict(world=world, branches=result, planner=planner)
    audit(data)
    return data


def audit(data):
    world = block(SEED, "shipping", 2)[2]
    require(wire(world) == wire(data["world"]) and set(data["branches"]) == set(BRANCHES), "joint drift")
    truth = world["truth"]
    for row in data["branches"].values():
        for rec in row["ledger"]:
            check_receipt(rec)
        for quote in row["quotes"]:
            check_receipt(quote["receipt"])
            trial = quote["trial"]
            original = world if row["remember"] else dict(world, history=[])
            checked = blocks.judge(original, row["policy"], "main", trial["steps"])
            require(wire(checked) == wire(trial["assessment"]) and checked["released"], "invalid K")
        for key, divisor in [("first", 3), ("second", 4)]:
            doc = row[key]
            amount = doc["document"][truth["field"]] * int(Fraction(truth["rate"], divisor) + Fraction(1, 2))
            require(doc["action"]["action"] == "ANSWER" and wire(doc["action"]["value"]) == wire(amount)
                    and doc["k"]["proof"]["formula"] == truth
                    and doc["action"]["basis"] == doc["plan"]["basis"], "wrong refund")
        stop = row["blocked"]
        require(stop["action"] == "RECHECK" and stop["requested"] == ["B"] and not stop["basis"]
                and stop["preserved"] == [row["first"]["plan"]["basis"][0]], "wrong recovery")
        if row["remember"]:
            same = [x == y for x, y in zip(row["first"]["plan"]["basis"], row["second"]["plan"]["basis"])]
            require(same == [True, False, False] and row["first"]["k"] == row["second"]["k"], "wrong links")
        require(sum(row["cost"].values()) == row["total"], "joint price")
    return {k: r["total"] for k, r in data["branches"].items()}
