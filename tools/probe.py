"""Один и тот же сценарий для исходного ядра, изменённого файла и отката."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from continuum_next.store import Store

entries = [
    {"kind": "claim", "id": "sensor", "text": "Sensor is calibrated"},
    {"kind": "claim", "id": "reading", "text": "Reading is usable", "requires": ["sensor"]},
    {"kind": "evidence", "id": "initial", "claim": "sensor", "stance": "supports",
     "source": "bench:1", "text": "Initial test passed"},
    {"kind": "evidence", "id": "reading1", "claim": "reading", "stance": "supports",
     "source": "run:1", "text": "Reading in range"},
]
challenge = {"kind": "evidence", "id": "repeat", "claim": "sensor", "stance": "contradicts",
             "source": "bench:2", "text": "Reference drift observed"}

with tempfile.TemporaryDirectory(dir=".work") as d:
    path = Path(d) / "state.sqlite3"
    a = Store(path, actor="A")
    t = a.create_task("Sensor", "Validate readings", "Check calibration")
    task = t["id"]
    a.claim_task(task, expected_revision=1)
    try:
        a.checkpoint_task(task, "Repeat", "Initial calibration", expected_revision=2, entries=entries)
    except TypeError as exc:
        if "unexpected keyword argument 'entries'" not in str(exc):
            raise
        print(f"atomic publication unavailable: {exc}")
        print("revision after refusal:", a.get_task(task)["revision"])
    else:
        b = Store(path, actor="B")
        b.claim_task(task, expected_revision=3)
        b.checkpoint_task(task, "Recalibrate", "Drift detected", expected_revision=4, entries=[challenge])
        c = Store(path, actor="C")
        for rev in (3, 5):
            packet = c.handoff(task, revision=rev)
            print("revision", rev, json.dumps({x["id"]: x["state"] for x in packet["claims"]}, sort_keys=True))
        print("evidence retained:", len(packet["evidence"]), "next:", packet["task"]["next_step"])
