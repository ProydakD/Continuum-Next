"""Сигнал смены объекта без фонового процесса."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store

OLD = b"items\n16\n"
NEW = b"items\n15\n"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def probe(root, action):
    db = root / "probe.db"
    author = Store(db, actor="author")
    task = author.create_task("Count", "Inspect export", "Compare")["id"]
    author.claim_task(task, expected_revision=1)
    source = root / "export.csv"
    pin = root / "pin"
    source.write_bytes(OLD)
    os.link(source, pin)
    initial = digest(source)
    author.checkpoint_task(task, "Confirm", "16", expected_revision=2, entries=[
        dict(kind="claim", id="count", text="16"),
        dict(kind="evidence", id="file", text="16", claim="count", source=source.name,
             stance="supports", sha256=initial),
        dict(kind="claim", id="other", text="Independent"),
        dict(kind="evidence", id="aux", text="OK", claim="other", source="other", stance="supports"),
    ])
    if action == "touch":
        source.touch()
    elif action.startswith("swap"):
        incoming = root / "incoming"
        incoming.write_bytes(NEW if action == "swap_new" else OLD)
        incoming.replace(source)
        if action == "swap_back":
            source.unlink()
            os.link(pin, source)
    elif action.startswith("edit"):
        source.write_bytes(NEW)
        if action == "edit_back":
            source.write_bytes(OLD)

    heir = Store(db, actor="heir")
    heir.claim_task(task, expected_revision=3)
    heir.verify_source(task, "file", expected_revision=4, sha256=digest(source),
                       conditions="local", reason="file digest")
    states = {c["id"]: c["state"] for c in heir.handoff(task)["claims"]}
    assert states["other"] == "supported"
    changed = digest(source) != initial
    return dict(expected_event=action not in ("idle", "touch"), digest=changed,
                pin_or_digest=changed or not source.samefile(pin), states=states)


results = {}
for action in ("idle", "touch", "swap_same", "swap_new", "edit", "swap_back", "edit_back"):
    with TemporaryDirectory() as work:
        results[action] = probe(Path(work), action)
print(json.dumps(results))
