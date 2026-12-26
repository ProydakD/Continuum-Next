"""Схема происхождения как достижимость контакта под нагрузкой."""
from collections import Counter
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store


def assemble(db):
    store = Store(db, actor="architect")
    key = store.create_task("Orders", "Contract", "Inspect")["id"]
    store.claim_task(key, expected_revision=1)
    entries = []
    for name, parent, sources in (("policy", [], "px"), ("format", ["policy"], "xf"),
                                  ("orders", ["format"], "o")):
        entries.append(dict(kind="claim", id=name, text=name, requires=parent))
        for line in sources:
            entries.append(dict(kind="evidence", id=name + "." + line, text=name, claim=name,
                                stance="supports", conditions="local", version="1", source="api:" + line))
    store.finish_task(key, "OK", expected_revision=2, conclusions=["orders"], entries=entries)
    base = dict(kind="business", text="Integer", scope="orders", reason="API", version="1",
                conditions="local", expected_revision=0)
    store.publish_rule(key="orders.quantity", source="api:o", origin_task=key,
                       origin_evidence="orders.o", **base)
    store.publish_rule(key="orders.note", source="api:n", **base)
    packet = store.handoff(key)
    wiring = {c["id"]: (c["requires"], {e["source"] for e in packet["evidence"] if e["claim"] == c["id"]})
              for c in packet["claims"]}
    return wiring


def powered(wiring, broken, node):
    dependencies, parallel = wiring[node]
    return bool(parallel - broken) and all(powered(wiring, broken, p) for p in dependencies)


summary = Counter()
traces = {}
for order in permutations("pxf"):
    with TemporaryDirectory() as work:
        db = Path(work) / "rules.db"
        circuit = assemble(db)
        heir = Store(db, actor="reviewer")
        broken = set()
        trace = []
        for line in order:
            source = "api:" + line
            broken.add(source)
            predictions = dict(circuit=powered(circuit, broken, "orders"),
                               primary=bool(circuit["orders"][1] - broken),
                               any_change=not any(lines & broken for _, lines in circuit.values()))
            args = dict(source=source, version="2", conditions="local", reason="New contract")
            preview = heir.impact(**args)
            heir.impact(**args, confirm=preview["digest"])
            states = {row["key"]: row["current"] for row in heir.project_rules()["rules"]}
            summary["independent_off"] += not states["orders.note"]
            live = states["orders.quantity"]
            trace.append(int(live))
            for method, predicted in predictions.items():
                summary[method + "_errors"] += predicted != live
            summary["observations"] += 1
        traces["".join(order)] = trace
print(json.dumps(dict(metrics=summary, traces=traces)))
