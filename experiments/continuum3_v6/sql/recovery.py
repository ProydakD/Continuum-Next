"""Испытание WAL: два вида записи, обе стороны COMMIT, два повтора."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from .journal import Journal
from .storage import encode


def cases():
    coords = dict(scope="shop", version="v1", conditions="prod")
    put = dict(op="put", source="probe", source_version="r1", **coords)
    entries = [dict(put, id="a", key="amount", payload="price"),
               dict(put, id="b", key="tax", payload="taxable", requires=["amount"])]
    for op in ("put", "withdraw"):
        event = (dict(put, id="c", key="payment", payload="payable", requires=["tax"])
                 if op == "put" else dict(op="withdraw", id="w", target="a", reason="type"))
        for phase in ("before", "after"):
            yield dict(case=f"{op}-{phase}", arm="sql", project="wal", prefix=entries,
                       change=event, phase=phase, coordinates=coords)


def check(actual, expected):
    if actual != expected:
        raise AssertionError((actual, expected))


def probe(path: Path, assignment: dict) -> dict:
    entries, event = assignment["prefix"], assignment["change"]
    coords, phase = assignment["coordinates"], assignment["phase"]
    request = dict(op="select", keys=["amount", "tax", "payment"], **coords)
    word = "payable" if event["op"] == "put" else "taxable"
    with Journal(path) as journal:
        acknowledged = [journal.apply(item) for item in entries]
        initial = journal.query(request)
        search = journal.search(word, **coords)
        check([item["id"] for item in search], [] if word == "payable" else ["a", "b"])

    cmd = [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".crash", str(path), phase]
    stopped = subprocess.run(cmd, input=encode(event).encode(), capture_output=True, timeout=60)
    after = phase == "after"
    check((stopped.returncode, stopped.stdout, stopped.stderr), (72 if after else 71, b"", b""))
    sizes = {suffix: file.stat().st_size for suffix in ("", "-wal", "-shm")
             if (file := Path(str(path) + suffix)).exists()}
    start = perf_counter_ns()
    with Journal(path) as journal:
        recovered = journal.query({"op": "changes"})
        read = perf_counter_ns()
        checked = journal.query({"op": "audit"})
        audited = perf_counter_ns()
        prefix = entries + ([event] if after else [])
        check(recovered, {"rev": len(prefix), "events": prefix, "next": None})
        check(checked, {"rev": len(prefix), "ok": True})
        recovered_select = journal.query(request)
        recovered_search = journal.search(word, **coords)
        retries = [journal.apply(event), journal.apply(event)]
        check(retries, [dict(rev=3, repeated=after), dict(rev=3, repeated=True)])
        final = journal.query(request)
        final_search = journal.search(word, **coords)
        check([item["id"] for item in final_search],
              ["a", "b", "c"] if word == "payable" else [])
        check([r["reason"] for r in final["rows"]], [None] * 3 if event["op"] == "put"
              else ["withdrawn", "prerequisite", "missing"])
        check(journal.query(request | {"at": 2}), initial)
        check(recovered_select, final if after else initial)
        check(recovered_search, final_search if after else search)
        check(journal.query({"op": "changes"}), {"rev": 3, "events": entries + [event], "next": None})
        check(journal.query({"op": "audit"}), {"rev": 3, "ok": True})
    return dict(exit=stopped.returncode, stdout=stopped.stdout.decode(), stderr=stopped.stderr.decode(),
                acknowledged=acknowledged, recovered=recovered, first_select=recovered_select,
                historical=initial, before_retry_audit=checked, retries=retries, final_select=final,
                initial_search=search, recovered_search=recovered_search, final_search=final_search,
                sizes_after_stop=sizes, open_and_changes_ns=read-start, audit_ns=audited-read)


def run(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=False)
    with (out / "assignments.jsonl").open("xb") as assignments:
        for item in cases():
            assignments.write(encode(item).encode() + b"\n")
    with tempfile.TemporaryDirectory(dir=out) as temp, (out / "events.jsonl").open("xb") as rows:
        for item in cases():
            now = datetime.now(timezone.utc).isoformat()
            result = probe(Path(temp) / (item["case"] + ".db"), item)
            row = dict(project="wal", case=item["case"], step=1, arm="sql", utc=now,
                       visible_sha256=sha256(encode(item).encode()).hexdigest(),
                       action="crash", result=result, violations=[],
                       cost={"open_and_changes_ns": result["open_and_changes_ns"],
                             "audit_ns": result["audit_ns"]})
            rows.write(encode(row).encode() + b"\n")
            print(item["case"], result["exit"], result["recovered"]["rev"], result["retries"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
