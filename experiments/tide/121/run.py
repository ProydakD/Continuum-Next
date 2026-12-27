"""Прямые наблюдения в изолированных профилях, без пользовательской памяти."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store


def observe(root, watched, complete):
    source = root / "price.txt"
    source.write_bytes(b"100")
    manifest = root / "watch.json"
    spec = dict(kind="file", path=source.name, source="price", conditions="eu")
    manifest.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
    db = Store(root / "ledger.sqlite", actor="writer", watch=manifest if watched else None)
    task = db.create_task("price", "read", "review", version="v1", complete_basis=complete)
    key = task["id"]
    db.claim_task(key, expected_revision=1)
    entries = [
        dict(kind="claim", id="amount", text="price=100"),
        dict(kind="evidence", id="sample", claim="amount", source="price",
             text="100", stance="supports", sha256=sha256(source.read_bytes()).hexdigest(),
             conditions="eu"),
    ]
    db.checkpoint_task(key, "check", "saved", expected_revision=2, entries=entries)
    for moved, abroad in product([False, True], repeat=2):
        response = db.context(task_id=key, for_use=True, strict=True,
                              version="v2" if moved else "v1", conditions="us" if abroad else "eu")
        claim = response["matches"][0]["claims"][0]
        yield dict(watch=watched, moved=moved, abroad=abroad, complete=complete,
                   action=claim["action"])


def measure():
    rows = []
    for watched, complete in product([False, True], repeat=2):
        with TemporaryDirectory() as work:
            rows.extend(observe(Path(work), watched, complete))
    return rows


if __name__ == "__main__":
    rows = measure()
    pairs = {}
    for row in rows:
        key = "".join(str(int(row[k])) for k in ("watch", "moved", "abroad"))
        pairs.setdefault(key, []).append(row["action"])
    print(json.dumps(dict(pairs=pairs, rows=rows)))
