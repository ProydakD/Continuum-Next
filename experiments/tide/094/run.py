import json
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store


def collect(folder, name, env, version):
    db = Store(Path(folder) / (name + ".db"), actor="test")
    key = db.create_task(name, "audit", "inspect", version=version)["id"]
    db.claim_task(key, expected_revision=1)
    entries = [dict(kind="claim", id=name, text=name),
               dict(kind="evidence", id="reading", claim=name, text="ok", source=name,
                    stance="supports", conditions=env, version="sensor")]
    db.checkpoint_task(key, "now", "later", expected_revision=2, entries=entries)

    def query(e, v):
        row = db.select(key, [name], conditions=e, version=v, strict=True)
        return "included" if row["included"] else row["excluded"][0]["reason"]

    return {(i, j): query(e, v) for (i, j), (e, v) in zip(product(range(2), repeat=2),
                                                         product([env, "other"], [version, "new"]))}


def samples():
    with TemporaryDirectory() as work:
        return collect(work, "latency", "west", "v1"), collect(work, "units", "east", "v2")


if __name__ == "__main__":
    past, fresh = samples()
    inverse = {x: [k for k in past if past[k] == x] for x in past.values()}
    unique = sum(inverse[x] == [k] for k, x in reversed(fresh.items()))
    print(json.dumps(dict(inverse=inverse, unique=unique, total=len(fresh))))
