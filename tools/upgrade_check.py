"""Проверка обновления на снимках из Git и журнале, созданном клиентом 2.2."""
from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from continuum_next import ConflictError, IntegrityError, Store, __version__
from continuum_next.ledger import canonical

ROOT = Path(__file__).resolve().parents[1]
BASE = "0f19fe34e106f18624063a621faaa208d4af4653"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def old_client(operation, filename):
    """Только в отдельном интерпретаторе со старым пакетом."""
    require(__version__ == "2.2.0", "wrong legacy client")
    if operation == "reject":
        try:
            Store(filename, create=False).create_task("Unexpected", "Write", "Stop")
        except IntegrityError as error:
            require("unsupported version" in str(error), "unexpected failure")
            return str(error)
        raise RuntimeError("2.2 accepted schema 3")

    store = Store(filename, actor="legacy", create=operation == "seed")
    if operation == "seed":
        key = store.create_task("Contract", "Quantity", "Observe")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "Review", "Checked", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="type", text="Integer"),
            dict(kind="evidence", id="sample", claim="type", source="fixture", stance="supports", text="Old"),
            dict(kind="evidence", id="spec", claim="type", source="contract", stance="supports",
                 text="Schema", version="v1", conditions="dev"),
            dict(kind="claim", id="wire", text="JSON"),
            dict(kind="evidence", id="codec", claim="wire", source="format", stance="supports",
                 text="Encoding", version="v1", conditions="dev")])
        store.checkpoint_task(key, "Check", "Retired", expected_revision=3, entries=[
            dict(kind="withdraw", target="sample", reason="Outdated")])
        args = dict(source="contract", previous_version="v1", version="v2", conditions="dev", reason="String")
        store.impact(**args, confirm=store.impact(**args)["digest"])
        store.create_task("Control", "Separate workspace", "Read", "other")
    with closing(sqlite3.connect(filename)) as db:
        return [store.audit(ws) for ws, in db.execute("SELECT DISTINCT workspace FROM events ORDER BY workspace")]


def legacy(directory, operation, path):
    command = ("import sys,json; sys.path.insert(0,sys.argv[1]); from upgrade_check import old_client; "
               "print(json.dumps(old_client(*sys.argv[2:])))")
    return json.loads(subprocess.check_output([sys.executable, "-I", "-B", "-c", command, str(directory),
                                               operation, str(path)], cwd=directory))


def snapshot(path):
    store = Store(path, create=False)
    with closing(sqlite3.connect(path)) as db:
        schema = db.execute("PRAGMA user_version").fetchone()[0]
        events = db.execute("SELECT * FROM events ORDER BY seq").fetchall()
        ids = db.execute("SELECT DISTINCT workspace,task_id FROM events ORDER BY workspace,task_id").fetchall()
        reviews = [json.loads(body) for body, in db.execute("SELECT payload FROM events WHERE action='source_reviewed'")]
    require(all("review_scope" not in r and "binding" not in r for r in reviews), "legacy review gained scope")
    withdrawals = []
    for ws, key in ids:
        packet = store.handoff(key, ws)
        for group in ("claims", "evidence", "attempts", "experiments"):
            withdrawals.extend((ws, key, group, row["id"], row["withdrawal"])
                               for row in packet[group] if row.get("withdrawal"))
    audits = [store.audit(ws) for ws in sorted({ws for ws, _ in ids})]
    return schema, dict(audits=audits, events=len(events), events_sha256=digest(events),
                        tasks=len(ids), ids_sha256=digest(ids), withdrawals=len(withdrawals),
                        withdrawals_sha256=digest(withdrawals), unscoped_reviews=len(reviews))


def check_scope(path, upgraded):
    store = Store(path, review_scope="release:probe:" + "1" * 64)
    with closing(sqlite3.connect(path)) as db:
        key, = db.execute("SELECT task_id FROM events WHERE action='source_reviewed'").fetchone()
    packet = store.handoff(key)
    require(packet["claims"][0]["state"] == "stale", "legacy review lost in release scope")
    require(packet["evidence"][0]["withdrawal"]["revision"] == 4, "withdrawal lost")
    args = dict(source="format", previous_version="v1", version="v2", conditions="dev", reason="Change")
    preview = store.impact(**args)
    require(preview["affected_tasks"] == 1, "scope test needs a real change")
    try:
        result = store.impact(**args, confirm=preview["digest"])
    except ConflictError as exc:
        require(not upgraded and "upgrade" in str(exc), "unexpected review rejection")
    else:
        require(upgraded and result["status"] == "applied", "unexpected scoped write")
        for reader, wire in ((store, "stale"), (Store(path), "supported")):
            states = {c["id"]: c["state"] for c in reader.handoff(key)["claims"]}
            require(states == {"type": "stale", "wire": wire}, "legacy/global and release scopes mixed")


def verify(directory, path, synthetic):
    original = sha256(path.read_bytes()).hexdigest()
    old = legacy(directory, "read", path)
    schema, before = snapshot(path)
    require(schema == (2 if synthetic else 1), "unexpected source schema")
    require(before["audits"] == old, "legacy audit differs")
    if synthetic:
        require(before["unscoped_reviews"] == before["withdrawals"] == 1, "seed incomplete")
        check_scope(path, False)

    target = path.with_suffix(".updated")
    result = Store(path, create=False).upgrade_copy(target)
    require((result["previous_schema"], result["schema"], result["verified"]) == (schema, 3, before["audits"]),
            "upgrade report differs")
    require(snapshot(target) == (3, before), "migration changed events, IDs, anchors or withdrawals")
    for audit in before["audits"]:
        Store(target).audit(audit["workspace"], anchor=audit["anchor"])
    refusal = legacy(directory, "reject", target)
    require(snapshot(target) == (3, before), "old client changed target")
    if synthetic:
        check_scope(target, True)
    Store(target).create_task("After", "Upgrade", "Confirm", "migration")
    require(Store(target).audit("migration")["events"] == 1, "new client failed to write")
    require(legacy(directory, "read", path) == before["audits"], "rollback failed")
    require(snapshot(path) == (schema, before) and sha256(path.read_bytes()).hexdigest() == original,
            "original changed")

    if schema == 1:
        ordinary = path.with_suffix(".ordinary")
        shutil.copyfile(path, ordinary)
        Store(ordinary).create_task("Ordinary", "Write", "Read", "migration")
        current, written = snapshot(ordinary)
        require(current == 2 and legacy(directory, "read", ordinary) == written["audits"],
                "ordinary schema 1 write incompatible with 2.2")
    return dict(schema=schema, source_sha256=original, **before, upgraded=3, legacy_refusal=refusal,
                rollback=True, ordinary_write_schema=2 if schema == 1 else None, scoped_write_test=synthetic)


def run():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)

    revision = git("rev-parse", "HEAD").decode().strip()
    paths = git("ls-tree", "-r", "--name-only", revision, "artifacts", "stock_audit").decode().splitlines()
    journals = [p for p in paths if p.endswith((".sqlite3", ".sqlite", ".db"))]
    require(journals, "no archived databases")
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        archive = directory / "client.zip"
        git("archive", "--format=zip", "-o", str(archive), BASE, "continuum_next")
        with ZipFile(archive) as package:
            package.extractall(directory)
        shutil.copyfile(__file__, directory / "upgrade_check.py")
        checked = {}
        for i, name in enumerate(journals):
            path = directory / f"{i}.sqlite3"
            path.write_bytes(git("show", revision + ":" + name))
            checked[name] = verify(directory, path, False)
        path = directory / "synthetic.sqlite3"
        legacy(directory, "seed", path)
        checked["synthetic-2.2.0"] = verify(directory, path, True)
    return dict(legacy=BASE, archive_revision=revision, python=platform.python_version(),
                sqlite=sqlite3.sqlite_version, platform=sys.platform,
                core_sha256=digest({p.name: sha256(p.read_bytes()).hexdigest()
                                    for p in sorted((ROOT / "continuum_next").glob("*.py"))}),
                checked=checked)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
