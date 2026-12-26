"""Чтение, запись и восстановление копий профиля из трёх раздельных установок."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import time
import venv

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "tools"), str(HERE / "review273/checks/review272"),
                str(HERE / "review273/checks/review272/tools")]
from alias_probe import TARGET, negative, positive, start
from check_272 import reject_finish
from cross import canonical, check, sha, state
from cursor_274 import ERROR, PIN

PIN = {**PIN, "274": "1c70779c4a407ac9d7da1a53225ca011ec4c8ab9c5e088036568864c42099ac5"}
SCRIPTS = "Scripts" if os.name == "nt" else "bin"
PY = "python.exe" if os.name == "nt" else "python"
CLI = "continuum-next.exe" if os.name == "nt" else "continuum-next"
ISO = ["-I", "-B", "-X", "utf8"]


def save(path, obj):
    with path.open("xb") as f:
        f.write(canonical(obj) + b"\n")


def load(path):
    return json.loads(path.read_bytes())


def invoke(logs, key, command, *, cwd=None, expected=0):
    args = list(map(str, command))
    start_ns = time.perf_counter_ns()
    run = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    save(logs / (key + ".json"), dict(argv=args, exit=run.returncode, expected=expected,
                                     elapsed_ns=time.perf_counter_ns() - start_ns))
    for stream in ("stdout", "stderr"):
        (logs / (key + "." + stream)).write_bytes(getattr(run, stream))
    check(run.returncode == expected, (key, run.returncode, run.stderr[-1000:]))
    return run


def link(task, plan):
    return dict(task_id=task, experiment=plan, method="read.b", hit=["yes"], miss=["no"])


def seed(cn):
    # Неполная карта и поздний конфликт в конце второй страницы.
    first, alias = positive("b", "1", "scan.b", "yes"), positive("a", "2", "alias", "no")
    foreign, local = negative("a", "stage"), positive("b", "local", "scan.b", "yes")
    sources = []
    for proof, name, value in [(first[0], "signal", b"yes"), (alias[0], "alias", b"no"),
                               (foreign, "foreign", b"other"), (local[0], "local", b"yes")]:
        Path(name).write_bytes(value)
        proof.pop("version")
        proof["sha256"] = sha(value)
        sources.append(dict(kind="file", path=name, source=proof["source"], conditions=proof["conditions"]))
    save(Path("watch.json"), dict(workspace="lab", sources=sources))
    save(Path("local.json"), local)
    db = opened(cn, "seed.db")
    task, donor = start(db, "current"), start(db, "past")
    links = [link(k, "scan.b") for k in (task, donor)]
    save(Path("policy.json"), dict(workspace="lab", task_id=task, scope="service", bindings=links, **TARGET))
    batches = [first, *[[dict(first[1], id=f"padding.{i}") for i in range(n, n+16)]
                         for n in range(0, 64, 16)], alias + [foreign]]
    for rev, items in enumerate(batches, 3):
        db.checkpoint_task(donor, "Report", "Measured", expected_revision=rev, release=False, entries=items)
    db.backup(Path("backup.db").resolve())


def opened(cn, path):
    return cn.Store(Path(path).resolve(), actor="reviewer", strict=True, watch=Path("watch.json").resolve())


async def inspect_profile(stage, logs, cn, ver, prior):
    from mcp import Client, StdioServerParameters
    cli = Path(sys.prefix) / SCRIPTS / CLI
    if stage == "seed":
        seed(cn)
    path = Path({"seed": "seed.db", "restore": "restore.db"}.get(stage, "work.db")).resolve(strict=True)
    db = opened(cn, path)
    mapping = load(Path("policy.json"))
    task, donor = [b["task_id"] for b in mapping["bindings"]]
    if stage == "writer":
        return db.checkpoint_task(donor, "Report", "Revoke", expected_revision=9, release=False,
                                  entries=[dict(kind="withdraw", target="extra.a", reason="foreign")])
    before = state(db)
    reject_finish(db, task, 3)
    check(before == state(db), "premature finish")
    opts = ["--db", str(path), "--actor", "reviewer", "--strict", "--watch", str(Path("watch.json").resolve())]
    server = StdioServerParameters(command=str(cli), args=[*opts, "serve"], env=dict(os.environ))
    trace = dict(before=before, version=ver, package=str(cn.__file__), process=os.getpid(), pages={}, rejected=[],
                 premature_finish="blocked")
    old_pages = {} if prior is None else load(prior)["pages"]
    async with Client(server, mode="legacy", read_timeout_seconds=180) as client:
        async def ask(tag, args, refuse=False):
            policy_file = Path("current.json")
            policy_file.write_bytes(canonical(args["policy"]))
            flags = [*opts, "--json", "recommend", task, "--compare-history", "--policy", str(policy_file)]
            for k in ("version", "conditions", "objective", "max_cost", "snapshot", "offset"):
                if k in args:
                    flags.extend(["--" + k.replace("_", "-"), str(args[k])])
            call = await asyncio.to_thread(invoke, logs, stage + "-" + tag, [cli, *flags], expected=2 if refuse else 0)
            response = await client.call_tool("continuum_recommend", dict(task_id=task, **args))
            rec = dict(is_error=response.is_error, content=response.structured_content,
                       messages=[str(getattr(c, "text", "")) for c in response.content], request=args)
            save(logs / f"{stage}-{tag}.mcp.json", rec)
            if refuse:
                try:
                    db.recommend(task, **args)
                except ValueError as exc:
                    check(str(exc) == ERROR, str(exc))
                else:
                    raise ValueError(f"{tag}: cursor accepted")
                check(call.stderr.decode().strip() == "ValueError: " + ERROR and not call.stdout.strip(), "CLI")
                check(response.is_error and not response.structured_content and ERROR in " ".join(rec["messages"]), "MCP")
                trace["rejected"].append(tag)
                return
            page = db.recommend(task, **args)
            check(not response.is_error and page == json.loads(call.stdout) == response.structured_content, tag)
            check(len(canonical(page)) <= 24576 and page["verified"] is False, "budget or verification")
            return page

        async def stale(tag, args, first):
            for pos in (0, first["next_offset"]):
                await ask(f"{tag}-{pos}", dict(args, offset=pos, snapshot=first["snapshot"]), True)

        async def walk(goal, name):
            settings = dict(**TARGET, objective=goal, compare_history=True, policy=mapping)
            other = "after-" + goal if stage == "downgrade" else goal
            if stage in ("upgrade", "downgrade") and name == goal:
                await stale(goal + "-old", settings, old_pages[other][0])
            first = page = await ask(name + "-first", settings)
            check(first["next_offset"] and not first["warnings"], "expected multiple pages")
            pages = trace["pages"][name] = [first]
            while page["next_offset"] is not None:
                pos = page["next_offset"]
                check(pos > page["offset"], "non-monotone")
                page = await ask(f"{name}-{pos}", dict(settings, snapshot=first["snapshot"], offset=pos))
                check(page["snapshot"] == first["snapshot"] and page["offset"] == pos, "bad page")
                pages.append(page)
            observed = [r for p in pages for r in p["observations"]]
            expected = ["trial.1", *[f"padding.{n}" for n in range(64)], "trial.2"]
            check([r["attempt"] for r in observed] == expected, "observation ordering")
            defective = ver == "272" and stage in ("seed", "restore")
            leader = "scan.b" if defective and goal == "note_rank" else "scan.a"
            check(all(p["recommended"] == leader for p in pages), "ranking")
            check(sum(r["used"] for r in observed) == int(defective), "vote")
            if not defective:
                check(all(r["reason"] == "conflicting_observations" for r in observed), "conflict")
            return settings, first

        for goal in ("score", "one_probe", "note_rank"):
            settings, first = await walk(goal, goal)
        check(state(db) == before, "read-only")
        if stage == "upgrade":
            await stale("map", dict(settings, policy=dict(mapping, bindings=[*mapping["bindings"], link(donor, "alias")])), first)
            await stale("limit", dict(settings, max_cost=2), first)
            Path("signal").write_bytes(b"no")
            try:
                await stale("watch", settings, first)
            finally:
                Path("signal").write_bytes(b"yes")
            check(state(db) == before, "refusals")
            invoke(logs, "second-client", [sys.executable, *ISO, __file__, "worker", "writer", ver, logs])
            trace["written"] = state(db)
            await stale("donor", settings, first)
            for goal in ("score", "one_probe", "note_rank"):
                _, later = await walk(goal, "after-" + goal)
            check(first["head"] == later["head"] and first["snapshot"] != later["snapshot"], "donor change")
            check(state(db) == trace["written"], "read after other writer")
            added = start(db, "new task")
            db.checkpoint_task(added, "Report", "Local", expected_revision=3, release=False,
                               entries=load(Path("local.json")))
            done = db.finish_task(added, "Done", expected_revision=4, conclusions=["b"], strict=True, **TARGET)
            check(done["completion"] == "verified", "local evidence")
            save(Path("added.json"), added)
        if stage in ("upgrade", "downgrade", "reopen"):
            added = load(Path("added.json"))
            check(db.get_task(added)["completion"] == "verified" and
                  db.select(added, ["b"], strict=True, **TARGET)["included"], "reverse compatibility")
            trace["completion"] = "verified"
    trace["after"] = state(db)
    if stage != "upgrade":
        check(before == trace["after"], "unexpected write")
    else:
        check(before["ddl"] == trace["after"]["ddl"] and before["schema"] == trace["after"]["schema"], "schema")
    return trace


def install(work, logs, label, wheel):
    check(sha(wheel.read_bytes()) == PIN[label], label)
    prefix = work / label
    venv.EnvBuilder(with_pip=False).create(prefix)
    exe = prefix / SCRIPTS / PY
    invoke(logs, label + "-pip", [sys.executable, *ISO, "-m", "pip", "--python", exe, "install",
                                  "--no-index", "--no-deps", "--no-compile", wheel], cwd=work)
    # Extras MCP из уже проверенного окружения, только в новых venv.
    site = next(prefix.glob("Lib/site-packages" if os.name == "nt" else "lib/python*/site-packages"))
    # На Windows простого sys.path недостаточно: pywin32.pth подключает pywintypes.
    extras = ascii(sysconfig.get_path("purelib"))
    (site / "offline_mcp.pth").write_bytes(f"import site; site.addsitedir({extras})\n".encode())
    result = invoke(logs, label + "-version", [prefix / SCRIPTS / CLI, "--version"], cwd=work)
    check(result.stdout.decode().strip() == "continuum-next 2.7." + label[-1], "CLI version")
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    work, dest = opt.work.resolve(), opt.out.resolve()
    work.mkdir(parents=True)
    dest.mkdir(parents=True)
    exes = {}
    check(version("mcp") == "2.3.0", "mcp extra")
    for label in PIN:
        base = HERE / "wheel" if label == "274" else opt.repo.resolve() / f"artifacts/cn-{label}/accepted/wheel"
        wheel, = base.glob("*.whl")
        exes[label] = install(work, dest, label, wheel)
    for old in ("272", "273"):
        root, logs = work / ("профиль " + old), dest / old
        root.mkdir()
        logs.mkdir()

        def run(stage, ver, prior=None):
            cmd = [exes[ver], *ISO, __file__, "worker", stage, ver, logs]
            if prior:
                cmd.append(logs / (prior + ".stdout"))
            result = invoke(logs, stage, cmd, cwd=root)
            print(old, stage, ver, flush=True)
            return json.loads(result.stdout)

        seed_state = run("seed", old)
        pristine = sha((root / "seed.db").read_bytes())
        backup = sha((root / "backup.db").read_bytes())
        shutil.copyfile(root / "seed.db", root / "work.db")
        update = run("upgrade", "274", "seed")
        check(update["before"] == seed_state["after"], "initial state")
        for goal, pages in seed_state["pages"].items():
            current = update["pages"][goal]
            check(pages[0]["snapshot"] != current[0]["snapshot"], "legacy stamp")
            if old == "273":
                check([dict(p, snapshot=None) for p in pages] == [dict(p, snapshot=None) for p in current],
                      "2.7.3 payload changed")
        rollback = run("downgrade", old, "upgrade")
        check(update["after"] == rollback["before"], "old read of new data")
        for goal in ("score", "one_probe", "note_rank"):
            pages = rollback["pages"][goal]
            latest = update["pages"]["after-" + goal]
            check(pages[0]["snapshot"] != latest[0]["snapshot"], "downgrade token")
            check([dict(p, snapshot=None) for p in pages] == [dict(p, snapshot=None) for p in latest],
                  "data after withdrawal")
        again = run("reopen", "274")
        check(again["before"] == rollback["after"], "reopen")
        shutil.copyfile(root / "backup.db", root / "restore.db")
        restored = run("restore", old)
        check(restored["pages"] == seed_state["pages"], "restored pages")
        check(sha((root / "seed.db").read_bytes()) == pristine and
              sha((root / "restore.db").read_bytes()) == backup == sha((root / "backup.db").read_bytes()), "backup")
        for key in ("audit", "dump", "ddl"):
            check(restored["after"][key] == seed_state["before"][key], "restore " + key)
        check(restored["after"]["schema"][0] == seed_state["before"]["schema"][0], "schema after backup")
        states = [seed_state, update, rollback, again, restored]
        pages = [p for r in states for seq in r["pages"].values() for p in seq]
        summary = dict(old=old, stages=[r["version"] for r in states], installed=True, pages=len(pages),
                       max_bytes=max(len(canonical(p)) for p in pages),
                       refusals=sum(len(r["rejected"]) for r in states), backup=backup, pristine=pristine,
                       verified=again["completion"], restored=True)
        save(logs / "result.json", summary)
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        import continuum_next as cn
        stage, ver, logs, *prior = sys.argv[2:]
        check(cn.__version__ == version("continuum-next") == "2.7." + ver[-1], "wrong distribution")
        check(Path(cn.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "wrong import")
        print(json.dumps(asyncio.run(inspect_profile(stage, Path(logs), cn, ver, Path(prior[0]) if prior else None))))
    else:
        main()
