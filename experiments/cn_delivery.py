"""Одна БД и разные процессы. Протокол отказа, возврата источника и новой сдачи."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical

TARGET = dict(version="v1", conditions="local")


def _hash(db: Path):
    with closing(sqlite3.connect(db)) as conn:
        return sha256("\n".join(conn.iterdump()).encode()).hexdigest()


def run(root):
    db, watch = root / "history.db", root / "watch.json"
    subject = "data/approved.tsv"
    source = root / subject
    source.parent.mkdir()
    source.write_bytes(b"count=17")
    watch.write_text(canonical(dict(workspace="lab", sources=[
        dict(kind="file", path=subject, source=subject, conditions="local")])), encoding="utf-8")
    first = Store(db, watch=watch, actor="author")
    key = first.create_task("count=17", "Verify export", "Compare export", version="v1",
                            required_conclusions=["count"])["id"]

    def observation(name):
        return dict(kind="evidence", id=name, claim="count", stance="supports", conditions="local",
                    text="count=17", source=subject, sha256=sha256(source.read_bytes()).hexdigest())

    first.claim_task(key, expected_revision=1)
    first.checkpoint_task(key, "verify", "count=17", expected_revision=2, entries=[
        dict(kind="claim", id="count", text="count=17"), observation("original")])
    history = []

    def step(state):
        argv = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--db", str(db),
                "--watch", str(watch), "--json", "next-step", subject, "--version", "v1", "--conditions", "local"]
        raw = subprocess.check_output(argv, timeout=30)
        reply = json.loads(raw)
        if reply["task"]["task_id"] != key:
            raise RuntimeError("another task found")
        history.append(dict(state=state, response=reply))
        return reply

    step("handed_off")
    second = Store(db, actor="reviewer", watch=watch, create=False)
    source.write_bytes(b"count=16")
    preview = second.scan()
    source.write_bytes(b"count=15")
    before = _hash(db)
    try:
        second.scan(confirm=preview["digest"])
    except ConflictError as exc:
        error = str(exc)
    else:
        raise RuntimeError("accepted stale confirmation")
    if _hash(db) != before:
        raise RuntimeError("partial event or index mutation")
    current = second.scan()
    applied = second.scan(confirm=current["digest"])
    repeated = second.scan(confirm=current["digest"])
    step("confirmed_change")
    source.write_bytes(b"count=17")
    step("return_unconfirmed")
    restoration = second.scan(confirm=second.scan()["digest"])
    after = step("return_confirmed")
    claimed = second.claim_task(key, expected_revision=after["task"]["revision"])
    before = _hash(db)
    try:
        second.finish_task(key, "old", conclusions=["count"], expected_revision=claimed["revision"], **TARGET)
    except ConflictError as exc:
        stale = str(exc)
    else:
        raise RuntimeError("old observation resurrected on return")
    if _hash(db) != before or source.read_bytes() != b"count=17":
        raise RuntimeError("state changed on rejection")
    done = second.finish_task(key, "result measured", expected_revision=claimed["revision"],
                              conclusions=["count"], entries=[observation("fresh")], **TARGET)
    step("new_measurement")
    archived = first.handoff(key, revision=3)
    with closing(sqlite3.connect(db)) as conn:
        events = conn.execute("SELECT revision,action,digest FROM events ORDER BY seq").fetchall()
    return dict(schema="cn.delivery/1", task_id=key, history=history, events=events, stale_confirmation=error,
                old_digest=preview["digest"], new_digest=current["digest"], applied=applied["status"],
                repeat=repeated["status"], restoration=restoration["status"], rejected_old=stale,
                completion=done["completion"], historical=archived["claims"], audit=second.audit())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        result = run(Path(work))
    if options.out:
        with options.out.open("x", encoding="utf-8", newline="\n") as out:
            out.write(canonical(result) + "\n")
    else:
        print(json.dumps(result, indent=2))
