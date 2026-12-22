"""I. Один источник знаний, шесть способов чтения и одинаковая заявка на возврат."""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .codec import ROOT, digest, require, wire
from .m.adapter import Graph, receipt, check_receipt

ARMS = ("R0", "R1", "R2", "R3", "R4", "R5")


def example(seed):
    rng = Random(f"order:{seed}")
    fmt = rng.choice(["int", "str"])
    quantity = rng.randrange(1, 200)
    return dict(quantity_format=fmt, divisor=rng.randint(2, 31),
                args={"quantity": str(quantity) if fmt == "str" else quantity, "price": rng.randrange(100, 100000)})


def truth(config):
    args = config["args"]
    return int(args["quantity"]) * int(Fraction(args["price"], config["divisor"]) + Fraction(1, 2))


def primary(graph, snapshot):
    rows = []
    reader = graph.open()
    for key in ("A", "B", "C", "D"):
        node = snapshot["nodes"][key]
        ref = node["ref"]
        origin = reader.handoff(ref["task_id"], revision=ref["revision"])
        evidence, = [e for e in origin["evidence"] if e["id"] in ref["evidence_ids"]]
        raw = json.loads(evidence["text"])
        require(digest(raw) == node["scope"]["version"], "measurement drift")
        rows.append(dict(source=key, scope=node["scope"], ref=ref, raw=raw))
    return rows


def fresh_snapshot(root):
    # Новый процесс без старого Python-состояния; участник не видит путь к проекту.
    script = ("import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
              "from experiments.continuum3_v3.m.adapter import Graph;print(json.dumps(Graph(Path(sys.argv[2])).snapshot()))")
    out = subprocess.check_output([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c",
                                   script, str(ROOT), str(root)], cwd=root, timeout=60)
    return json.loads(out)


def note(facts):
    return "\n".join(f"{key}: {wire(val)}" for key, val in sorted(facts.items()))


def read_note(text):
    return {k: json.loads(v) for k, v in (line.split(": ", 1) for line in text.splitlines())}


def _restore(rows, header):
    # Прибор здесь возвращает конфигурацию, не готовое правило с зависимостями.
    nodes = {}
    for row in rows:
        k, raw = row["source"], row["raw"]
        require(digest(raw) == row["scope"]["version"], "raw record changed")
        nodes[k] = dict(scope=row["scope"], ref=row["ref"], requires=["A", "B"] if k == "C" else [],
                        action="use", value=raw["value"], rule_action="use", origin_action="use", reasons=[])
    return dict(**header, nodes=nodes)


def _hand(plan, snapshot):
    nodes, args = snapshot["nodes"], plan["args"]
    quantity = args["quantity"]
    if nodes["A"]["value"]["format"] == "str":
        quantity = str(quantity)
    divisor = nodes["B"]["value"]["divisor"]
    q, remainder = divmod(args["price"], divisor)
    amount = int(quantity) * (q + (remainder * 2 >= divisor))
    return dict(action="ANSWER", type="int", value=amount, basis=plan["basis"], args=args, next_source="")


def _judge(action, expected, args, basis):
    errors = []
    if action.get("action") != "ANSWER":
        return {"category": "technical" if action.get("technical") else "excess_refusal",
                "errors": [action.get("reason", "missing")], "correct": False, "wrong": False}
    for key, val in dict(type="int", value=expected, basis=basis, args=args, next_source="").items():
        if wire(action.get(key)) != wire(val):
            errors.append(key)
    return dict(category="wrong" if errors else "correct", errors=errors,
                correct=not errors, wrong=bool(errors))


def _basis(snapshot):
    return [dict(id=k, scope=snapshot["nodes"][k]["scope"], ref=snapshot["nodes"][k]["ref"])
            for k in ("A", "B", "C")]


def _request(arm, readings, snapshot, args):
    packet = dict(args=args, measurements=readings,
                  header={k: v for k, v in snapshot.items() if k != "nodes"})
    if arm != "R0":
        packet["rules"] = snapshot["nodes"]
    if arm == "R5":
        text = note(packet)
        require(wire(read_note(text)) == wire(packet), "text facts lost")
        return text
    if arm == "R4":
        del packet["measurements"]
    return wire(packet)


def _arm(arm, graph, encoded):
    from .e import execute, refund_plan
    started = perf_counter_ns()
    body = read_note(encoded) if arm == "R5" else json.loads(encoded)
    if arm == "R0":
        snap = _restore(body["measurements"], body["header"])
    else:
        snap = dict(**body["header"], nodes=body["rules"])
    ids = ("A", "B", "C")
    if arm in ("R3", "R4"):
        roots = [key for key, node in snap["nodes"].items() if node["action"] == "use"
                 and node["value"].get("op") == "refund"]
        root, = roots
        ids = (*snap["nodes"][root]["requires"], root)
    plan = refund_plan(snap, ids=ids, args=body["args"])
    selected = perf_counter_ns()
    stats = {}
    if arm in ("R0", "R1", "R5"):
        proposal = _hand(plan, snap)
        action = proposal
    else:
        proposal = plan
        blob = wire(snap)
        reader = (lambda: json.loads(blob)) if arm == "R4" else graph.snapshot
        action = execute(plan, reader, expected_args=body["args"], stats=stats)
    return dict(input=encoded, input_bytes=len(encoded.encode()), plan=plan, proposal=proposal, action=action,
                cost=dict(selection_ns=selected-started, application_ns=perf_counter_ns()-selected,
                          proof=stats, external=0, reconstructed=int(arm == "R0") * 4))


def run(config):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        graph = Graph(folder / "seed")
        started = perf_counter_ns()
        graph.seed(quantity_format=config["quantity_format"], divisor=config["divisor"])
        seed_ns = perf_counter_ns() - started
        snapshot = fresh_snapshot(graph.root)
        require(snapshot == graph.snapshot(), "different snapshot on restart")
        readings = primary(graph, snapshot)
        arms = {}
        for arm in ARMS:
            copy = graph.backup(folder / arm)
            encoded = _request(arm, readings, snapshot, config["args"])
            result = _arm(arm, copy, encoded)
            result["score"] = _judge(result["action"], truth(config), config["args"], _basis(snapshot))
            arms[arm] = result
        data = dict(snapshot=snapshot, raw=readings, receipt=receipt(graph.open()), arms=arms,
                    seed_ns=seed_ns, seed_external=5, expected=truth(config))
        audit(config, data)
        return data


def audit(config, data):
    events = check_receipt(data["receipt"], anchor=data["snapshot"]["anchor"])
    for row in data["raw"]:
        ref = row["ref"]
        matches = [e for e in events if e["task_id"] == ref["task_id"]]
        proofs = [entry for e in matches for entry in e["payload"].get("entries", [])
                  if entry["kind"] == "evidence" and entry["id"] in ref["evidence_ids"]]
        require(matches[-1]["digest"] == ref["head"] and digest(row["raw"]) == row["scope"]["version"]
                and len(proofs) == 1 and proofs[0]["text"] == wire(row["raw"])
                and proofs[0]["source"] == row["source"], "missing primary event")
    arms, snapshot = data["arms"], data["snapshot"]
    restored = _restore(data["raw"], {k: v for k, v in snapshot.items() if k != "nodes"})
    require(wire(restored) == wire(snapshot), "raw/rules drift")
    require(set(arms) == set(ARMS) and data["expected"] == truth(config), "reader set drift")
    require(arms["R1"]["input"] == arms["R2"]["input"] and
            wire(arms["R1"]["plan"]) == wire(arms["R2"]["plan"]), "matched plan drift")
    for mode, row in arms.items():
        require(row["input"] == _request(mode, data["raw"], snapshot, config["args"])
                and len(row["input"].encode()) == row["input_bytes"], "reader packet drift")
        expected = _judge(row["action"], truth(config), config["args"], _basis(snapshot))
        require(wire(row["score"]) == wire(expected), "reader judgement drift")
        require(wire(row["proposal"]) == wire(row["action"] if mode in ("R0", "R1", "R5") else row["plan"]),
                "reader decision drift")
    return {key: val["score"]["category"] for key, val in arms.items()}


def maintenance():
    """В простой JSON поступают исходные изменения и подтверждения, не готовая выдача."""
    with TemporaryDirectory() as tmp:
        graph = Graph(Path(tmp))
        graph.seed()
        simple_path = Path(tmp) / "projection.json"
        started = perf_counter_ns()
        raw = {k: json.loads((graph.folder("main") / (k + ".json")).read_bytes()) for k in "ABCDN"}
        simple_path.write_bytes(wire({"files": raw, "retired": []}).encode())
        init_ns = perf_counter_ns() - started
        rows = []
        for source, value in [("N", {"note": "new"}), ("A", {"format": "str"}), ("B", {"divisor": 4}),
                              ("A", {"format": "str"})]:
            event = dict(source=source, value=value)
            for phase in ("change", "confirm") if source != "N" else ("change",):
                start = perf_counter_ns()
                if phase == "change":
                    graph.change(source, value)
                else:
                    graph.recover()
                nodes = graph.snapshot()["nodes"]
                active = sorted(k for k in nodes if nodes[k]["action"] == "use")
                elapsed = perf_counter_ns() - start
                start = perf_counter_ns()
                local = json.loads(simple_path.read_bytes())
                files = local["files"]
                if phase == "change":
                    files[source] = dict(generation=files[source]["generation"]+1, value=value)
                    if source in ("A", "B"):
                        local["retired"] = [source, "C"]
                else:
                    local["retired"] = []
                simple_path.write_bytes(wire(local).encode())
                state = json.loads(simple_path.read_bytes())
                current = sorted(set("ABCD") - set(state["retired"]))
                json_ns = perf_counter_ns() - start
                require(current == active and all(nodes[k]["value"] == files[k]["value"] for k in current),
                        "different projections")
                rows.append(dict(event=event, phase=phase, store=active, simple=current,
                                 new_measurements=2 if phase == "confirm" else 0,
                                 store_ns=elapsed, json_ns=json_ns, bytes=simple_path.stat().st_size,
                                 sqlite_bytes=graph.open().path.stat().st_size))
        return dict(json_init_ns=init_ns, rows=rows, receipt=receipt(graph.open()))
