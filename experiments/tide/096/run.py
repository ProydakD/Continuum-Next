from importlib import import_module
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store

protocol = import_module("experiments.tide.095.run")
grid = list(product(range(2), repeat=2))


def observe(path, points):
    db = Store(path, actor="tester")
    uid = db.create_task("matrix", "scope", "read", version="v0")["id"]
    db.claim_task(uid, expected_revision=1)
    entries = [dict(kind="claim", id="T", text="rate")]
    for e, v in points:
        entries.append(dict(kind="evidence", id=f"s{e}{v}", source=f"source{e}{v}",
                            text="ok", claim="T", version="r1", project_version=f"v{v}",
                            conditions=f"e{e}", stance="supports"))
    db.checkpoint_task(uid, "now", "later", expected_revision=2, entries=entries)
    rows = {}
    for e, v in grid:
        answer = db.select(uid, ["T"], conditions=f"e{e}", version=f"v{v}", strict=True)
        rows[e, v] = "included" if answer["included"] else answer["excluded"][0]["reason"]
    return rows


def replay(train, rows):
    for pair, result in rows.items():
        prediction = protocol.decode(train, result, lambda i: rows[protocol.mask(pair, i)])
        if prediction is not None:
            desired = tuple(a if b == 0 else 0 for a, b in zip(pair, prediction))
            yield [pair, desired, rows[desired] == "included"]


if __name__ == "__main__":
    past, _ = protocol.lab.samples()
    with TemporaryDirectory() as work:
        diagonal = [(0, 0), (1, 1)]
        results = []
        for i, order in enumerate([diagonal, diagonal[::-1]]):
            rows = observe(Path(work) / f"{i}.db", order)
            results.append(dict(outcomes=list(rows.values()), repairs=list(replay(past, rows))))
        print(json.dumps(dict(results=results)))
