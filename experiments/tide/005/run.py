import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from importlib import import_module
from itertools import product
from unittest.mock import patch

pause = import_module("experiments.tide.004.run").pause


def probe(path, author, guest, release, delay, renewals, move):
    with patch("continuum_next.store.time.time", return_value=1800000000):
        writer = Store(path, actor=author)
        key = pause(writer, release, renewals)
    with patch("continuum_next.store.time.time", return_value=1800000000 + delay):
        reader = Store(path, actor=guest)
        task = reader.get_task(key)
        own = task["lease_owner"] == guest
        live = (task["lease_until"] or 0) > 1800000000 + delay
        try:
            if move == "claim":
                reader.claim_task(key, expected_revision=task["revision"])
            else:
                reader.checkpoint_task(key, "Continue", "Second", expected_revision=task["revision"])
            ok = True
        except ConflictError:
            ok = False
        return (move, task["status"], own), (move, live, live and own), ok


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        path = Path(d) / "trial.db"
        rows = list(product(("b", "a"), (True, False), ("claim", "step")))
        train = [probe(path, "a", g, r, 0, 0, m) for g, r, m in rows]
        test = [probe(path, "b", g, r, t, 1, m) for g, r, m in rows for t in (599, 600, 601)]
        scores = [sum({r[i]: r[2] for r in train}.get(x[i]) == x[2] for x in test)
                  for i in range(2)]
        print(json.dumps(dict(test=len(test), status=scores[0], seat=scores[1])))
