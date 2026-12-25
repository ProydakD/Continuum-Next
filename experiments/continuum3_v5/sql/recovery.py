"""Воспроизводимый опыт с потерей подтверждения по обе стороны COMMIT."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from . import Journal


def _check(actual, expected) -> None:
    if actual != expected:
        raise AssertionError((actual, expected))


def probe(path: Path, phase: str) -> dict:
    path = path.resolve()
    coordinates = {"scope": "shop", "version": "v1", "conditions": "prod"}
    entries = []
    for key in ("amount", "payment", "delivery", "date", "ban"):
        event = {"op": "put", "id": f"e{len(entries) + 1}", "key": key, **coordinates,
                 "source": "probe", "source_version": "r1", "payload": key}
        if key in ("payment", "delivery"):
            event["requires"] = ["amount"]
        entries.append(event)
    change = {"op": "withdraw", "id": "w6", "target": "e1", "reason": "new field type"}
    request = {"op": "select", **coordinates, "keys": [e["key"] for e in entries]}
    with Journal(path) as journal:
        acknowledged = [journal.apply(event) for event in entries]
    command = [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".crash", str(path), phase]
    root = Path(__file__).resolve().parents[len(__package__.split("."))]
    stopped = subprocess.run(command, cwd=root, input=json.dumps(change).encode(), capture_output=True)
    after = phase == "after"
    _check((stopped.returncode, stopped.stdout, stopped.stderr), (72 if after else 71, b"", b""))
    sizes = {suffix: file.stat().st_size for suffix in ("", "-wal", "-shm")
             if (file := Path(str(path) + suffix)).exists()}
    start = time.perf_counter_ns()
    with Journal(path) as journal:
        recovered = journal.query({"op": "changes"})
        read = time.perf_counter_ns()
        checked = journal.query({"op": "audit"})
        audited = time.perf_counter_ns()
        prefix = entries + ([change] if after else [])
        _check(recovered, {"rev": len(prefix), "events": prefix, "next": None})
        _check(checked, {"rev": len(prefix), "ok": True})
        recovered_select = journal.query(request)
        historical = journal.query(request | {"at": 5})
        _check([r["action"] for r in historical["rows"]], ["use"] * 5)
        retry = journal.apply(change)
        _check(retry, {"rev": 6, "repeated": after})
        final = journal.query(request)
        _check([r["reason"] for r in final["rows"]],
               ["withdrawn", "prerequisite", "prerequisite", None, None])
        _check(final["rows"][3:], historical["rows"][3:])
        _check(recovered_select, final if after else historical)
        _check(journal.query({"op": "changes"}), {"rev": 6, "events": entries + [change], "next": None})
        _check(journal.query({"op": "audit"}), {"rev": 6, "ok": True})
    return {"phase": phase, "exit": stopped.returncode, "acknowledged": acknowledged,
            "pending": change, "recovered": recovered, "first_select": recovered_select,
            "before_retry_audit": checked, "retry": retry, "final_select": final,
            "sizes_after_stop": sizes, "open_and_changes_ns": read - start,
            "audit_ns": audited - read}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        evidence = {"started": datetime.now(timezone.utc).isoformat(),
                    "probes": [probe(Path(temp) / (p + ".db"), p) for p in ("before", "after")]}
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(evidence, file, ensure_ascii=False, indent=2)
        file.write("\n")
    for result in evidence["probes"]:
        print(result["phase"], result["exit"], result["recovered"]["rev"], result["retry"],
              result["open_and_changes_ns"], result["audit_ns"])
