"""E6: сбои и совместимость на заново созданных локальных журналах."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter

from continuum_next import ConflictError, Store
from continuum_next.store import storage_busy
from experiments.cn_ops_scale import fingerprint, graph, require
from experiments.cn_ops_sync import Prefix, WORKSPACE, transfer


ROOT = Path(__file__).resolve().parents[1]
CLIENTS = {
    "1.0": "6504286ad2272e1be70a416610c31c02be34b571",
    "2.0": "c9eef0bb84056bb3089f49f495bd97d33dad4b5e",
    "base": "91d57cd75d32e2a5c7b62e852a43101864b17089",
    "start": "1d6b670d5ea55eb5636a8b4bc45210fd582ee0f7",
}


def _crash(path):
    class Interrupted(Store):
        def _append(self, conn, *args, **kwargs):
            conn.execute("PRAGMA cache_size=1")
            conn.execute("PRAGMA cache_spill=1")
            saved = super()._append(conn, *args, **kwargs)
            present = conn.execute("""SELECT 1 FROM search_snapshots s JOIN events e
                ON e.seq=s.updated_seq WHERE s.task_id=? AND e.seq=?""", (saved["id"], saved["updated_seq"]))
            if not present.fetchone():
                raise RuntimeError("failed to reach pre-commit injection")
            os._exit(73)  # Только дочерний процесс. Ни commit, ни finally/rollback.

    Interrupted(path, actor="crash", create=False).create_task("Interrupted", "Index", "Rollback")


def recovery(work: Path) -> dict:
    store = Store(work / "fault.db", actor="writer")
    task = store.create_task("Inventory", "Check", "Transfer")["id"]
    store.claim_task(task, expected_revision=1)
    store.checkpoint_task(task, "Continue", "Measured", entries=graph(3, 2), expected_revision=2)
    before = store.audit(diagnostics=True)
    expected = store.context("Inventory", for_use=True, full_scan=True)
    require(before["index_ready"] and len(expected["matches"]) == 1, "invalid precondition")
    child = multiprocessing.get_context("spawn").Process(target=_crash, args=(store.path,))
    child.start()
    child.join(45)
    if child.is_alive():
        child.terminate()
        child.join()
        raise TimeoutError("crash worker did not exit")
    require(child.exitcode == 73, "worker did not reach failure injection")
    wal = Path(str(store.path) + "-wal")
    wal_bytes = wal.stat().st_size if wal.exists() else 0
    reader = Store(store.path, create=False)
    require(reader.audit(diagnostics=True) == before and reader.context("Inventory", for_use=True) == expected
            and not reader.context("Interrupted", require_match=True)["matches"], "partial commit")
    snapshot = reader.backup(work / "restore.db")
    restored = Store(snapshot, create=False)
    require(restored.audit(diagnostics=True) == before and restored.handoff(task) == store.handoff(task),
            "backup differs")
    with store._tx(write=True) as db:
        db.execute("DROP TABLE search_terms")
    fallback = reader.audit(diagnostics=True)
    require(fallback == dict(before, index_ready=False) and reader.context("Inventory", for_use=True) == expected,
            "loss of index changed decision")
    rebuilt = reader.rebuild_index()
    require(reader.audit(diagnostics=True) == before and reader.context("Inventory", for_use=True) == expected,
            "rebuild changed decision")
    reader.create_task("Resumed", "Check", "New write")
    require(reader.audit()["events"] == before["events"] + 1 and restored.audit(diagnostics=True) == before,
            "restored copy not independent")
    return dict(pre_commit_exit=child.exitcode, orphan_wal_bytes=wal_bytes, before=before,
                restored_anchor=restored.audit()["anchor"], fallback=fallback, rebuilt=rebuilt,
                events_after_new_write=reader.audit()["events"])


def locked_writer(work: Path) -> dict:
    """Два независимых соединения. Контроль без переопределения штатного busy_timeout."""
    owner = Store(work / "locked.db", actor="owner")
    peer = Store(owner.path, actor="peer", create=False)
    first = owner.create_task("Inventory", "Check", "Transfer")["id"]
    other = owner.create_task("Unrelated", "Measure", "Transfer")["id"]
    with owner._tx(write=True) as db:
        task, ledger = owner._read(db, first, "lab")
        owner._append(db, task, ledger, "lab", "claimed", dict(seconds=600))
        timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
        start = perf_counter()
        observed = peer.get_task(first)
        read_ms = (perf_counter() - start) * 1000
        start = perf_counter()
        try:
            peer.claim_task(other, expected_revision=1)
        except sqlite3.OperationalError as exc:
            if not storage_busy(exc):
                raise
            code = exc.sqlite_errorname
        else:
            raise RuntimeError("another connection wrote while lock held")
        wait_ms = (perf_counter() - start) * 1000
    require(observed["revision"] == 1 and peer.get_task(first)["revision"] == 2, "dirty read")
    require(owner.audit()["events"] == 3 and peer.get_task(other)["revision"] == 1, "failed write persisted")
    retry = peer.claim_task(other, expected_revision=peer.get_task(other)["revision"])
    return dict(busy_timeout_ms=timeout, writer_ms=round(wait_ms, 3), reader_ms=round(read_ms, 3),
                error=code, read_revision=observed["revision"], after_reread_and_retry=retry["revision"])


def sync_trial(work: Path, size: int = 100) -> dict:
    source = Store(work / "left.db", actor="left")
    receiver = Store(work / "right.db", actor="right")
    task = source.create_task("Meter", "Project", "Read", WORKSPACE, request_key="first")["id"]
    for n in range(size - 1):
        source.create_task(f"Box {n}", "Check", "Review", WORKSPACE)

    def deliver(prefix):
        tick = perf_counter()
        end = transfer(source, receiver, prefix)
        elapsed = (perf_counter() - tick) * 1000
        require(receiver.audit(WORKSPACE) == source.audit(WORKSPACE), "replica differs")
        return end, round(elapsed, 3)

    prefix, initial_ms = deliver(Prefix())
    source.claim_task(task, WORKSPACE, expected_revision=1)
    source.checkpoint_task(task, "Next", "Checkpoint", WORKSPACE, expected_revision=2, entries=graph(3, 2))
    before = receiver.audit(WORKSPACE, diagnostics=True)
    with receiver._tx(write=True) as txn:
        txn.execute("""CREATE TRIGGER stop_batch BEFORE INSERT ON events WHEN NEW.revision=3
                       BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    try:
        deliver(prefix)
    except sqlite3.IntegrityError as exc:
        require(str(exc) == "interrupted", "unexpected fault")
    else:
        raise RuntimeError("interruption ignored")
    require(receiver.audit(WORKSPACE, diagnostics=True) == before, "partial suffix")
    with receiver._tx(write=True) as txn:
        txn.execute("DROP TRIGGER stop_batch")
    head, suffix_ms = deliver(prefix)
    repeat, repeat_ms = deliver(prefix)
    require(head == repeat and head.events == size + 2, "repeat appended history")
    require(receiver.context("Meter", WORKSPACE) == source.context("Meter", WORKSPACE, full_scan=True),
            "replica index differs")

    def reject_fork():
        left, right = source.audit(WORKSPACE), receiver.audit(WORKSPACE)
        try:
            transfer(source, receiver, head)
        except ConflictError as exc:
            require(left == source.audit(WORKSPACE) and right == receiver.audit(WORKSPACE), "branch lost")
            return dict(reason=str(exc), source=left, receiver=right)
        raise RuntimeError("unapproved merge")

    receiver.claim_task(task, WORKSPACE, expected_revision=3)
    receiver.checkpoint_task(task, "right", "local edit", WORKSPACE, expected_revision=4)
    ahead = reject_fork()
    source.claim_task(task, WORKSPACE, expected_revision=3)
    source.checkpoint_task(task, "left", "remote edit", WORKSPACE, expected_revision=4)
    fork = reject_fork()
    return dict(initial=vars(prefix), received=vars(head), retry=vars(repeat),
                initial_ms=initial_ms, two_events_ms=suffix_ms, retry_ms=repeat_ms,
                after_abort=before, receiver_ahead=ahead, concurrent_edits=fork)


def historical_sources(repo, target, commit):
    """Из фиксированной ревизии берём только модули Python. Никаких исторических БД."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, timeout=30)

    names = git("ls-tree", "--name-only", "-r", commit, "--", "continuum_next").decode().splitlines()
    (target / "continuum_next").mkdir(parents=True)
    for name in names:
        if name.endswith(".py") and Path(name).parent == Path("continuum_next"):
            (target / name).write_bytes(git("show", f"{commit}:{name}"))


_LEGACY = """
import sys, json
sys.path.insert(0,sys.argv[1])
from continuum_next import Store, __version__
from continuum_next.store import SCHEMA
store = Store(sys.argv[2], actor='old')
mode, key = sys.argv[3:]
if mode == "seed":
    key = store.create_task("Inventory", "Check", "Transfer", request_key="one")["id"]
    store.claim_task(key, expected_revision=1)
    store.finish_task(key, "Legacy", expected_revision=2, conclusions=["old"], entries=[
        dict(kind="claim", id="old", text="Record"),
        dict(kind="evidence", id="proof", text="Reading", source="meter", stance="supports", claim="old")])
elif mode == "write":
    store.claim_task(key, expected_revision=1)
    store.finish_task(key, "No evidence", expected_revision=2)
print(json.dumps(dict(version=__version__, schema=SCHEMA, key=key, audit=store.audit(),
                      conclusions=store.handoff(key)["task"]["conclusions"])))
"""


def compatibility(repo: Path, work: Path, commit: str):
    historical_sources(repo, work, commit)

    def legacy(path, operation, task=""):
        command = [sys.executable, "-B", "-I", "-X", "utf8", "-c", _LEGACY, str(work), str(path), operation, task]
        return json.loads(subprocess.check_output(command, cwd=work, timeout=45))

    source = work / "original.db"
    old = legacy(source, "seed")
    original_sha = sha256(source.read_bytes()).hexdigest()
    reader = Store(source, create=False)
    task = old["key"]
    require(reader.audit() == old["audit"] and reader.handoff(task)["task"]["conclusions"] == ["old"],
            "old reader disagrees")
    report = reader.upgrade_copy(work / "next.db")
    copy = Store(report["db"], create=False)
    require(report["previous_schema"] == old["schema"] and copy.audit() == old["audit"], "upgrade changed history")
    require(copy.handoff(task) == reader.handoff(task) and copy.audit(diagnostics=True)["index_ready"],
            "upgrade changed handoff or lost index")
    copy.create_task("New", "Write", "Review")
    require(copy.audit()["events"] == 4, "new client could not write")
    require(old == legacy(source, "read", task) and sha256(source.read_bytes()).hexdigest() == original_sha,
            "rollback original changed")
    result = dict(revision=commit, source=fingerprint(work), old=old, original_sha256=original_sha,
                  upgraded_schema=report["schema"], verified=report["verified"], rollback=True)
    if old["schema"] == 3:
        # Отдельная одноразовая копия. Не подменяем совместимость чтения гарантией совместной записи.
        sandbox = Store(copy.backup(work / "mixed.db"), create=False)
        guarded = sandbox.create_task("Guarded", "Audit", "Prove", version="v1",
                                      required_conclusions=["proof"])["id"]
        mixed = legacy(sandbox.path, "write", guarded)
        reopened = Store(sandbox.path, create=False).handoff(guarded)["task"]
        require(reopened.get("completion") == "unverified" and reopened["conclusions"] == [],
                "legacy writer elevated an empty completion")
        result["mixed_writer"] = dict(legacy_status=reopened["status"], new_completion=reopened["completion"],
                                      conclusions=mixed["conclusions"], safe_to_mix=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", required=True, type=Path, help="локальный Git-репозиторий Next")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = dict(schema="cn.operations/1", source=fingerprint(ROOT), python=sys.version, sqlite=sqlite3.sqlite_version,
                  drivers={p.name: sha256(p.read_bytes()).hexdigest() for p in (ROOT / "experiments").glob("cn_ops*.py")},
                  clients={})
    with args.output.open("x", encoding="utf-8", newline="\n") as out, tempfile.TemporaryDirectory() as work:
        try:
            root = Path(work).resolve()
            report["recovery"] = recovery(root)
            report["lock"] = locked_writer(root)
            report["server_tools_on_path"] = {name: shutil.which(name) is not None
                                              for name in ("postgres", "initdb", "pg_ctl", "psql", "mysqld", "mariadbd")}
            report["sync"] = sync_trial(root)
            for name, commit in CLIENTS.items():
                report["clients"][name] = compatibility(args.history, root / name, commit)
            from experiments.cn_ops_wheel import check_install

            report["wheel"] = check_install(root, ROOT)
            require(report["source"] == fingerprint(ROOT), "source changed during run")
            report["complete"] = True
        finally:
            json.dump(report, out, ensure_ascii=False, indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
