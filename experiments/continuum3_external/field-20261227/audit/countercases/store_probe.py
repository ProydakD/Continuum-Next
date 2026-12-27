"""Дополнительный локальный контраст к A. Только новые временные профили."""
from copy import deepcopy
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory, gettempdir


def probe(root, cases, canonical):
    root = root.resolve(strict=True)
    sys.path.insert(0, str(root))
    import continuum_next

    assert continuum_next.__version__ == "2.7.4"
    assert Path(continuum_next.__file__).resolve().parent == root / "continuum_next"
    temp = Path(gettempdir()).resolve()
    assert not temp.is_relative_to(Path(__file__).resolve().parents[2])
    for case in cases:
        original, spec = case["result"], case["spec"]
        other, = set(spec["pair"]) - {spec["source"]}
        assert set(original["files"]) == set(spec["pair"])
        assert all(re.fullmatch(r"[pq][a-f0-9]{2}", name) for name in original["files"])
        assert all(w["path"] in original["files"] for w in original["watch"])
        for moved in (False, True):
            entries = deepcopy(original["entries"])
            if moved:
                if spec["mode"] == "withdraw":
                    entries[-1]["target"] = "e-" + other
                else:
                    entries[-1]["claim"] = "other"
            with TemporaryDirectory(prefix="cn274-countercase-", dir=temp) as path:
                base = Path(path)
                for name, value in original["files"].items():
                    (base / name).write_bytes(canonical(value).encode())
                watch = base / "watch.json"
                watch.write_bytes(canonical(dict(workspace="lab", sources=original["watch"])).encode())
                db = continuum_next.Store(base / "case.sqlite", actor="oracle", strict=True, watch=watch)
                task = db.create_task("Check", "Compare", "Inspect", version=original["initial"])["id"]
                db.claim_task(task, expected_revision=1)
                db.checkpoint_task(task, "Read", "Replay", entries=entries, expected_revision=2)
                result = db.context(task_id=task, for_use=True, full_scan=True, **original["scope"])
                goal, = (c for c in result["matches"][0]["claims"] if c["id"] == "goal")
                if not moved:
                    assert original["claim"] == goal
                assert goal["action"] == ("use" if moved else "recheck")
                selected = db.select(task, ["goal"], **original["scope"])
                assert bool(selected["included"]) == moved
                print("Store 2.7.4", case["event"], "other" if moved else "original", goal["action"])
