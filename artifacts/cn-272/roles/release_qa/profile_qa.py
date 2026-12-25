"""Исполнять через изолированный Python с установленными continuum-next и mcp."""
from __future__ import annotations

import asyncio
from contextlib import closing
from hashlib import sha256
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import continuum_next as cn
from continuum_next.ledger import canonical
from mcp import Client, StdioServerParameters


step, expected, kit = sys.argv[1:]
prefix = Path(sys.prefix).resolve()
cli = prefix / "Scripts/continuum-next.exe"
metadata = distribution("continuum-next")
assert cn.__version__ == expected == metadata.version
assert Path(cn.__file__).resolve().is_relative_to(prefix)
assert metadata.metadata["Requires-Python"] == ">=3.11"
assert all("extra ==" in req for req in metadata.requires)
assert any(p.name == "continuum-next" and p.value == "continuum_next.cli:main"
           for p in metadata.entry_points)
assert cli.exists() and not (Path.cwd() / "continuum_next").exists()
sys.path.insert(0, str(Path(kit) / "tools"))
from check_272 import TARGET, reading, start, snapshot, compact, reject_finish


def new_profile(path):
    db = cn.Store(path, actor="reviewer", strict=True)
    target = start(db, "current")
    stage = dict(TARGET, conditions="stage")
    donor = start(db, "donor", stage)
    bindings = [dict(task_id=task, experiment=experiment, method="read.b", hit=["yes"], miss=["no"])
                for task, experiment in [(target, "scan.b"), (donor, "scan.b"), (donor, "old.b")]]
    policy = dict(workspace="lab", task_id=target, scope="service", **TARGET, bindings=bindings)
    Path("policy.json").write_bytes(canonical(policy).encode())
    positive = reading(3, True, TARGET, "scan.b")
    negative = reading(4, False, stage, "old.b")
    groups = [positive, negative]
    for i in range(4):
        groups.append([dict(positive[1], id=f"sample.{16 * i + j}") for j in range(16)])
    for rev, items in enumerate(groups, 3):
        db.checkpoint_task(donor, "Compare", "Report", expected_revision=rev, release=False, entries=items)
    db.audit()


def validate(db, target, donor):
    data = db.handoff(donor)
    b = next(c for c in data["claims"] if c["id"] == "b")
    assert (b["state"], b["support_sources"], b["counter_sources"]) == ("contested", 1, 1)
    local = db.recommend(donor, objective="note_rank", **TARGET)
    assert local["reason"] == "review_attempt_source" and local["recommended"] is None
    unbound = db.recommend(target, objective="note_rank", **TARGET)
    assert unbound["recommended"] == "scan.a" and not unbound["observations"]
    reject_finish(db, target, 3)
    reject_finish(db, donor, 9)


def via_cli(args, target, options):
    cmd = [cli, *args, "--json", "recommend", target, "--policy", "policy.json", "--compare-history"]
    for key in ("version", "conditions", "objective", "snapshot", "offset"):
        if key in options:
            cmd.extend(["--" + key, str(options[key])])
    result = subprocess.run(cmd, capture_output=True)
    assert result.returncode == 0, (result.stderr, result.returncode)
    return {"argv": [str(s) for s in cmd], "status": result.returncode, "stderr": result.stderr.decode(),
            "stdout": result.stdout.decode()}


async def transports(db, target, policy):
    args = ["--db", str(db.path), "--actor", "reviewer", "--strict"]
    params = StdioServerParameters(command=str(cli), args=[*args, "serve"], env=dict(os.environ))
    result = {"server": [str(cli), *args, "serve"], "goals": {}}
    async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
        for objective in ("note_rank", "score", "one_probe"):
            opts = dict(TARGET, policy=policy, compare_history=True, objective=objective)
            rows, pages = [], []
            while True:
                page = db.recommend(target, **opts)
                console = await asyncio.to_thread(via_cli, args, target, opts)
                response = await client.call_tool("continuum_recommend", dict(task_id=target, **opts))
                assert not response.is_error, response.content
                assert response.structured_content == page == json.loads(console["stdout"])
                size = len(canonical(page).encode())
                assert size <= 24576
                if not pages:
                    first = page
                assert page["snapshot"] == first["snapshot"] and page["recommended"] == first["recommended"]
                rows.extend(page["observations"])
                pages.append({"bytes": size, "offset": page["offset"], "api_equals_mcp_equals_cli": True,
                              "cli": console, "canonical_sha256": sha256(canonical(page).encode()).hexdigest()})
                if page["next_offset"] is None:
                    break
                assert page["next_offset"] > page["offset"]
                opts.update(snapshot=page["snapshot"], offset=page["next_offset"])
            assert len(pages) >= 2 and len(rows) == 66
            assert [r["order"] for r in rows] == list(range(66))
            assert rows[1]["reason"] == "conditions_changed" and not rows[1]["used"]
            if expected == "2.7.2":
                assert first["recommended"] == ("scan.b" if objective == "note_rank" else "scan.a")
                assert first["history_effect"]["choice_changed"] == (objective == "note_rank")
                assert first["history_effect"]["without_attempts"] == "scan.a"
                assert {r["id"]: r["estimate"] for r in first["ranked"]} == {"scan.a": "1/2", "scan.b": "2/3"}
                assert sum(r["used"] for r in rows) == 1
                assert sum(r["reason"] == "duplicate_source" for r in rows) == 64
            else:
                assert first["recommended"] is None and first["reason"] == "conflicting_evidence"
                assert not any(r["used"] for r in rows)
            result["goals"][objective] = {"first": compact(first), "pages": pages}
    return result


def audit(path):
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("pragma integrity_check").fetchall() == [("ok",)]
        assert not conn.execute("pragma foreign_key_check").fetchall()
        return {key: conn.execute(f"pragma {key}").fetchone()[0] for key in ("schema_version", "user_version")}


def main():
    results = {"step": step, "version": expected, "import": str(cn.__file__), "metadata": metadata.requires}
    if step == "clean":
        return results
    path = Path.cwd() / (step + ".db")
    if step == "original":
        assert not path.exists()
        new_profile(path)
    assert path.is_file()
    before = results["before"] = snapshot(path).hex()
    schema = results["schema"] = audit(path)
    policy = json.loads(Path("policy.json").read_bytes())
    target, donor = policy["task_id"], policy["bindings"][1]["task_id"]
    db = cn.Store(path, actor="reviewer", strict=True)
    db.audit()
    validate(db, target, donor)
    results.update(asyncio.run(transports(db, target, policy)))
    assert snapshot(path).hex() == before and audit(path) == schema
    results["read_only_and_strict_rejection"] = True
    if step == "upgrade":
        task = start(db, "added by new client")
        db.checkpoint_task(task, "Finish", "Verification", expected_revision=3, release=False,
                           entries=reading(9, True, TARGET, "scan.b"))
        done = db.finish_task(task, "Done", expected_revision=4, conclusions=["b"], strict=True, **TARGET)
        assert done["completion"] == "verified"
        Path("added.txt").write_bytes(task.encode())
        assert snapshot(path).hex() != before
    if step in ("upgrade", "after_write"):
        task = Path("added.txt").read_text()
        assert db.get_task(task)["completion"] == "verified"
        assert db.select(task, ["b"], strict=True, **TARGET)["included"]
        results["new_task"] = task
    db.audit()
    assert audit(path) == schema
    results["after"] = snapshot(path).hex()
    return results


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
