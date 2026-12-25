"""Из корня снимка 2.7.1: python -B -X utf8 ПУТЬ/trace.py НОВЫЙ_КАТАЛОГ."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from mcp import Client, StdioServerParameters

sys.path.insert(0, str(Path.cwd()))
from continuum_next import __version__, ConflictError
from continuum_next.ledger import canonical
from examples import planning_session as ex

out = Path(sys.argv[1]).resolve()


def save(name, value):
    (out / name).write_bytes((canonical(value) + "\n").encode())


def check(value, label):
    if not value:
        raise RuntimeError(label)


async def run(root):
    key, _, policy = ex.prepare(root)
    db = ex.journal(root)
    argv = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(db.path),
            "--watch", str(root / "watch.json"), "--actor", "operator"]
    save("policy.json", policy)
    save("server.json", [sys.executable, *argv, "serve"])

    def cli(name, *args, entries=None, code=0):
        cmd = [sys.executable, *argv, "--json", *args]
        save(name + ".command.json", cmd)
        if entries is not None:
            save(name + ".stdin", entries)
        job = subprocess.run(cmd, capture_output=True, timeout=30,
                             input=(out / (name + ".stdin")).read_bytes() if entries is not None else None)
        (out / (name + ".stdout")).write_bytes(job.stdout)
        (out / (name + ".stderr")).write_bytes(job.stderr)
        save(name + ".exit", job.returncode)
        check(job.returncode == code, name)
        return json.loads(job.stdout) if not code else job.stderr

    def state():
        audit = db.audit(diagnostics=True)
        return dict(revision=db.get_task(key)["revision"], events=audit["events"], anchor=audit["anchor"],
                    index_ready=audit["index_ready"])

    def checkpoint(name, rev, entries, code=0):
        return cli(name, "save", key, "--rev", str(rev), "--result", "Замер", "--next", "Сверить", "--keep",
                   "--entries", "-", entries=entries, code=code)

    rev = checkpoint("initial", 3, ex.measure(root, "north") + ex.measure(root, "south"))["revision"]
    params = StdioServerParameters(command=sys.executable, args=[*argv, "serve"])
    async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
        for reason in ("direct_observation_required", "already_confirmed"):
            start = state()
            for objective in ("score", "one_probe", "note_rank"):
                stage = reason + "-" + objective
                options = dict(**ex.TARGET, objective=objective, direct_confirmation=True, policy=policy,
                               compare_history=True)
                expected = db.recommend(key, **options)
                local = await asyncio.to_thread(cli, stage, "recommend", key, "--version", "v1",
                                                "--conditions", "bench", "--objective", objective,
                                                "--policy", str(root / "policy.json"), "--direct-confirmation",
                                                "--compare-history")
                reply = await client.call_tool("continuum_recommend", dict(task_id=key, **options))
                check(not reply.is_error, stage + " MCP")
                actual = reply.structured_content
                check(actual == local == expected, stage + " JSON")
                size = len(canonical(actual).encode())
                check(size <= 24576 and actual["reason"] == reason and actual["verified"] is False, stage)
                check(actual["revision"] == rev and actual["target"] == "west" and actual["required_outcome"] == "on",
                      stage + " fields")
                if reason == "direct_observation_required":
                    row = actual["ranked"][0]
                    check(actual["recommended"] == row["id"] == "test.west" and
                          row["hypotheses"] == ["north", "south", "west"] and row["remaining_hypotheses"] == ["west"],
                          stage + " plan")
                else:
                    check(actual["confirmed_by"] == dict(experiment="test.west", evidence_id="sample.west",
                                                          attempt="trial.west"), stage + " IDs")
                print(stage, size, actual["snapshot"], actual.get("confirmed_by") or actual["ranked"][0])
            check(state() == start, "recommend modified the task")
            if reason == "direct_observation_required":
                proof, trial = ex.measure(root, actual["target"], plan=row)
                err = await asyncio.to_thread(checkpoint, "truncated", rev,
                                              [proof, dict(trial, hypotheses=row["remaining_hypotheses"])], 2)
                check(b"hypotheses must match" in err and state() == start, "atomic rejection")
                print("truncated", start, "unchanged")
                args = dict(task_id=key, expected_revision=rev, result="Замер", next_step="Сверить",
                            release=False, entries=[proof, trial])
                save("checkpoint.args.json", args)
                reply = await client.call_tool("continuum_checkpoint_task", args)
                check(not reply.is_error, "MCP checkpoint")
                save("checkpoint.result.json", reply.structured_content)
                rev = reply.structured_content["task"]["revision"]
                check(rev == start["revision"] + 1 and state()["events"] == start["events"] + 1, "MCP revision")
    (root / "west").write_bytes(b"0")
    check(db.recommend(key, **options)["reason"] != "already_confirmed", "stale confirmation")
    try:
        db.finish_task(key, "Готово", conclusions=["west"], expected_revision=rev, **ex.TARGET)
    except ConflictError as exc:
        print("stale", str(exc), state())
    else:
        raise RuntimeError("stale delivery")


if __name__ == "__main__":
    out.mkdir(exist_ok=False)
    print(sys.version, __version__)
    for name in ("continuum_next/planning.py", "continuum_next/planning_history.py", "examples/planning_session.py"):
        print(name, sha256(Path(name).read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory() as work:
        asyncio.run(run(Path(work) / "station"))
