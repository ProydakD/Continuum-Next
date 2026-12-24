"""Один вход для исходного, изменённого и восстановленного архива модуля."""
import json
from hashlib import sha256
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from continuum_next import __version__, Store
from continuum_next.watch import Watch


def add(store, title, source, scope, revision):
    task = store.create_task(title, "read", "review", version=revision)["id"]
    store.claim_task(task, expected_revision=1)
    store.checkpoint_task(task, "wait", "record", expected_revision=2, entries=[
        dict(kind="claim", id="stock", text="Stock"),
        dict(kind="evidence", id="count", claim="stock", stance="supports", text="Checked",
             conditions=scope, source=source, sha256=sha256(b"v").hexdigest())])
    return task


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    store = Store(root / "db", actor="reader")
    source = "store/Inventory.ts"
    labels = {add(store, "Inventory.readCount", source, "live", "v1"): "real",
              add(store, "Inventory.saveCount and Audit.readCount", "lib/Audit.ts", "live", "v2"): "composite",
              add(store, "record", source, "live", "v2"): "live",
              add(store, "test", source, "test", "v2"): "test"}
    result = dict(version=__version__)
    for query in ("Inventory.readCount", "Audit.saveCount", source):
        args = dict(query=query, conditions="live", version="v2")
        reply = store.next_step(**args)
        assert reply == store.next_step(**args, full_scan=True)
        result[query] = [labels.get((reply["task"] or {}).get("task_id")), reply["match_status"],
                         [r["action"] for r in reply["warnings"] + reply["decisions"]]]
    leaf = {"type": ["integer", "null"], "exclusiveMinimum": 0, "exclusiveMaximum": 1}
    schema = dict(type="object", required=["n"], properties=dict(n=leaf))
    content = {"application/json": {"schema": schema}}
    doc = dict(openapi="3.1.1", paths={"/units": dict(get=dict(responses={"200": dict(content=content)}))})
    (root / "doc.json").write_text(json.dumps(doc), encoding="utf-8")
    watch = Watch.preview(root, dict(workspace="lab", sources=[
        dict(kind="openapi", source="units", path="doc.json", conditions="live",
             operation="GET /units 200 application/json", property=["n"], assertion="nullable")]))
    result["nullable"] = watch.observe()[0]["reason"]
    print(json.dumps(result, sort_keys=True))
