"""Сравнить копию живого формата 2.3.0 с чтением в 2.3.1, включая старый индекс."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from continuum_next import Store, __version__

ROOT = Path(__file__).resolve().parents[1]
BASE = "6eecc5008309d1a850428dd94f898d6e243bb5c0"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def open_store(path, create=False):
    return Store(path, actor="reader", strict=True, watch=path.parent / "watch.json", create=create)


def events(path):
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute("SELECT * FROM events ORDER BY seq").fetchall()
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def seed(path):
    sources, hashes = [], {}
    for name in ("meter", "report"):
        raw = (name + " v1").encode()
        (path.parent / name).write_bytes(raw)
        hashes[name] = sha256(raw).hexdigest()
        sources.append(dict(source=name, conditions="prod", kind="file", path=name))
    (path.parent / "watch.json").write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
    db = open_store(path, create=True)
    for name, complete in (("partial", False), ("complete", True)):
        task = db.create_task(name, "Check", "Plan", version="v1", complete_basis=complete)["id"]
        db.claim_task(task, expected_revision=1)
        entries = []
        for key, parents in (("meter", []), ("report", ["meter"])):
            entries.append(dict(kind="claim", id=key, text=key, requires=parents,
                                **({"complete_basis": True} if parents else {})))
            entries.append(dict(kind="evidence", id="obs." + key, claim=key, text="reading",
                                source=key, sha256=hashes[key], conditions="prod", stance="supports"))
        db.finish_task(task, "done", expected_revision=2, entries=entries, conclusions=["report"])
        ref = dict(origin_task=task, origin_evidence="obs.report")
        for key in (name, name + ".copy"):
            result = db.publish_rule(key, "Latency", kind="business", scope="client", reason="measurement",
                                     conditions="prod", source="report", sha256=hashes["report"],
                                     expected_revision=0, **ref)
            ref = dict(origin_task=result["id"], origin_evidence="primary")
        db.reopen_task(task, "changed", "measure", expected_revision=3)
        db.claim_task(task, expected_revision=4)
        db.checkpoint_task(task, "repeat", "change later than origin", expected_revision=5,
                           entries=[dict(kind="withdraw", target="obs.meter", reason="new measurement")])
    db.rebuild_index()


def read(path, legacy=False):
    db = open_store(path)
    table = {}
    for version in ("v1", "v2", "v3"):
        query = dict(conditions="prod", version=version)
        rules = db.project_rules(**query)["rules"]
        require(len(rules) == 4 and all(r["current"] for r in rules), "current is not applicability")
        query.update(for_use=True)
        indexed = db.context("Latency", **query)
        require(indexed == db.context("Latency", **query, full_scan=True), "search disagreement")
        by_id = {r["task_id"]: r for r in indexed["matches"]}
        actions = table[version] = {}
        for rule in rules:
            row = by_id[rule["id"]]
            direct = db.context(task_id=rule["id"], **query)
            require(direct == db.context(task_id=rule["id"], **query, full_scan=True), "focus disagreement")
            require(direct["matches"][0]["claims"] == row["claims"], "search differs from focus")
            require((row["revision"], row["head"]) == (rule["revision"], rule["head"]), "revision drift")
            expected = legacy or version == "v1" or rule["key"].startswith("complete")
            answer = "use" if expected else "recheck"
            require(rule["usable"] == expected and all(c["action"] == answer for c in row["claims"]),
                    f"{version} {rule['key']}: expected {answer}, got {row['claims']}")
            actions[rule["key"]] = answer
    return dict(audit=db.audit(), events=events(path), ready=db.audit(diagnostics=True)["index_ready"],
                actions=table, client=__version__)


def legacy(directory, path, create):
    # -I исключает подмену старого клиента из cwd, PYTHONPATH или user site.
    code = """import json, sys
sys.path.insert(0, sys.argv[1])
import upgrade_check_231 as check
check.require(check.__version__ == '2.3.0', 'wrong historical client')
path = check.Path(sys.argv[2])
if sys.argv[3] == 'seed':
    check.seed(path)
print(json.dumps(check.read(path, legacy=True)))"""
    return json.loads(subprocess.check_output([sys.executable, "-B", "-I", "-c", code,
                                              str(directory), str(path), "seed" if create else "read"],
                                             cwd=directory))


def run():
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        archive = root / "client.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASE, "continuum_next"],
                       cwd=ROOT, check=True)
        with ZipFile(archive) as files:
            files.extractall(root)
        shutil.copyfile(__file__, root / Path(__file__).name)
        original, copy = root / "old.db", root / "copy.db"
        before = legacy(root, original, True)
        require(before["ready"], "legacy index not ready")
        original_hash = sha256(original.read_bytes()).hexdigest()
        shutil.copyfile(original, copy)
        after = read(copy)
        require(not after["ready"] and after == read(copy), "unexpected legacy index state")
        open_store(copy).rebuild_index()
        rebuilt = read(copy)
        require(rebuilt == dict(after, ready=True), "reindex changed results")
        upgraded = root / "upgraded.db"
        open_store(original).upgrade_copy(upgraded)
        require(read(upgraded) == rebuilt, "upgrade changed results")
        require(before["events"] == after["events"] and before["audit"] == after["audit"], "journal drift")
        open_store(upgraded).audit(anchor=before["audit"]["anchor"])
        open_store(upgraded).create_task("after", "copy", "verify")
        require(legacy(root, original, False) == before and sha256(original.read_bytes()).hexdigest() == original_hash,
                "rollback failed")
        return dict(legacy=BASE, before=before, after=after, reindex=True, upgrade=True, rollback=True)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
