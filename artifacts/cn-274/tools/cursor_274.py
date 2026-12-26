"""Reproduce the 2.7.2/3 paging defect, or check a 2.7.4 candidate in both directions."""
import argparse
import asyncio
import collections
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "review273"))
from cursor_gate import create, digest
from cursor_upgrade import TARGET

PIN = {
    "272": "59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3",
    "273": "49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b",
}
ERROR = "planning snapshot changed; start with page one"
LAUNCH = ("import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
          "runpy.run_module('continuum_next',run_name='__main__')")
PYTHON = [sys.executable, "-I", "-S", "-B", "-X", "utf8"]


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def identity(path, folder):
    if path.is_file():
        require(path.suffix == ".whl", "expected a wheel or directory containing continuum_next")
        fingerprint = {"wheel_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    else:
        package = path / "continuum_next"
        require((package / "__init__.py").is_file(), "missing continuum_next/__init__.py")
        index = [(p.relative_to(path).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
                 for p in sorted(package.rglob("*.py"))]
        fingerprint = {"python_tree_sha256": hashlib.sha256(json.dumps(index).encode()).hexdigest()}
    code = ("import sys; sys.path.insert(0,sys.argv[1]); "
            "import continuum_next; print(continuum_next.__version__)")
    version = subprocess.check_output([*PYTHON, "-c", code, str(path)], cwd=folder, timeout=30)
    return dict(name=path.name, version=version.decode().strip(), **fingerprint)


def store_worker():
    sys.path.insert(0, sys.argv[2])
    from continuum_next import Store
    db = Store(Path("profile.db"), actor="operator", strict=True)
    req = json.load(sys.stdin)
    try:
        answer = db.recommend(**req)
    except ValueError as exc:
        if str(exc) != ERROR:
            raise
        answer = {"error": ERROR}
    print(json.dumps(answer))


def local(folder, path, mode, settings, resume):
    if mode == "store":
        args = [str(HERE), "--worker", str(path)]
        data = json.dumps(settings | resume).encode()
    else:
        args = ["-c", LAUNCH, str(path), "--db", "profile.db", "--strict", "--json",
                "recommend", settings["task_id"], "--policy", "policy.json",
                "--objective", "note_rank", "--compare-history", "--version", TARGET["version"],
                "--conditions", TARGET["conditions"]]
        if resume:
            args.extend(["--snapshot", resume["snapshot"], "--offset", str(resume["offset"])])
        data = b""
    p = subprocess.run([*PYTHON, *args], cwd=folder, input=data, capture_output=True, timeout=60)
    err = p.stderr.decode("utf8", "replace").strip()
    if mode == "cli" and p.returncode == 2 and not p.stdout.strip() and err == "ValueError: " + ERROR:
        return {"error": ERROR}
    require(p.returncode == 0, f"{mode} exited {p.returncode} {err[-600:]}")
    answer = json.loads(p.stdout)
    require(mode != "cli" or "error" not in answer, "CLI returned success for an error")
    return answer


async def batch(folder, path, mode, settings, requests):
    if mode != "mcp":
        return {key: local(folder, path, mode, settings, req) for key, req in requests.items()}
    from mcp import Client, StdioServerParameters
    server = StdioServerParameters(command=sys.executable, cwd=str(folder),
        args=["-I", "-B", "-X", "utf8", "-c", LAUNCH, str(path), "--db", str(folder / "profile.db"), "serve"])
    answers = {}
    async with Client(server, mode="legacy", read_timeout_seconds=60) as client:
        for key, req in requests.items():
            reply = await client.call_tool("continuum_recommend", dict(settings | req, strict=True))
            if reply.is_error:
                message = " ".join(getattr(c, "text", "") for c in reply.content)
                require(ERROR in message and not reply.structured_content, f"unexpected MCP error {message[:300]}")
                answers[key] = {"error": ERROR}
            else:
                require(isinstance(reply.structured_content, dict) and "error" not in reply.structured_content,
                        "missing structured MCP success")
                answers[key] = reply.structured_content
    return answers


def ids(page):
    return [r["id"] for r in page["ranked"]]


def expected(key, stable):
    middle = [f"scan.a{i:03d}" for i in range(130)]
    return (["scan.z"] if stable else []) + (["scan.b"] + middle if key == "272" else middle + ["scan.b"])


def measure(first, second, order):
    if "error" in second:
        return {"rejected": True, "error": second["error"]}
    rows = ids(first) + ids(second)
    counts = collections.Counter(rows)
    return dict(rejected=False, rows=len(rows), unique=len(counts),
                missing=sorted(set(order) - counts.keys()), extra=sorted(counts.keys() - set(order)),
                duplicates=sorted(k for k, n in counts.items() if n > 1),
                winners=[p["recommended"] for p in (first, second)],
                same_snapshot=first["snapshot"] == second["snapshot"],
                offset=first["next_offset"], last_offset=second["offset"],
                totals=[p["totals"]["ranked"] for p in (first, second)],
                done=second["next_offset"] is None,
                order_sha256=hashlib.sha256(json.dumps(rows).encode()).hexdigest())


async def exercise(folder, paths, policy, mode, stable):
    settings = dict(policy=policy, task_id=policy["task_id"], objective="note_rank",
                    compare_history=True, **TARGET)
    pairs = ([("272", "273"), ("273", "272")] if "candidate" not in paths else
             [(a, b) for old in PIN for a, b in [(old, "candidate"), ("candidate", old)]])
    # Each first page is reused verbatim. Restart processes before every second-page batch.
    starts = await asyncio.gather(*(batch(folder, p, mode, settings, {"first": {}}) for p in paths.values()))
    first = {k: item["first"] for k, item in zip(paths, starts)}
    requests = {}
    for key, page in first.items():
        require(page.get("offset") == 0 and page.get("snapshot") and
                0 < page["next_offset"] == len(ids(page)) < len(expected(key, stable)),
                f"invalid first page for {key}")
        requests[key] = dict(offset=page["next_offset"], snapshot=page["snapshot"])
    jobs = {}
    for dst in paths:
        calls = {dst: requests[dst]}
        for src, target in pairs:
            if target == dst:
                calls[src] = requests[src]
                # After the rejection the destination must still serve page one normally.
                if "candidate" in paths:
                    calls["restart_" + src] = {}
        jobs[dst] = batch(folder, paths[dst], mode, settings, calls)
    rest = dict(zip(paths, await asyncio.gather(*jobs.values())))
    controls, mixed = {}, {}
    for key, page in first.items():
        order = expected(key, stable)
        last = rest[key][key]
        item = measure(page, last, order)
        item["snapshot"] = page["snapshot"]
        item["ok"] = (not item["rejected"] and item["done"] and item["same_snapshot"]
                      and item["last_offset"] == item["offset"] and ids(page) + ids(last) == order
                      and item["totals"] == [len(order)] * 2 and item["winners"] == [order[0]] * 2)
        controls[key] = item
    for src, dst in pairs:
        order = expected(src, stable)
        last = rest[dst][src]
        item = measure(first[src], last, order)
        if "candidate" in paths:
            item["distinct_snapshots"] = first[src]["snapshot"] != first[dst]["snapshot"]
            item["restart_ok"] = rest[dst]["restart_" + src] == first[dst]
            item["ok"] = item["rejected"] and item["distinct_snapshots"] and item["restart_ok"]
        else:
            move = "scan.a%03d" % (first[src]["next_offset"] - 1 - int(stable))
            dup, missing = ("scan.b", move) if src == "272" else (move, "scan.b")
            item["ok"] = (not item["rejected"] and item["done"] and item["same_snapshot"]
                          and item["last_offset"] == item["offset"] and item["rows"] == len(order)
                          and item["unique"] == len(order) - 1 and not item["extra"]
                          and item["duplicates"] == [dup] and item["missing"] == [missing]
                          and item["totals"] == [len(order)] * 2
                          and item["winners"] == [order[0], expected(dst, stable)[0]])
        mixed[f"{src}_to_{dst}"] = item
    return dict(controls=controls, mixed=mixed)


async def run(args):
    paths = {}
    for key, sha in PIN.items():
        path = (args.repo / f"artifacts/cn-{key}/accepted/wheel/continuum_next-2.7.{key[-1]}-py3-none-any.whl").resolve(strict=True)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == sha, f"unexpected wheel {key}")
        paths[key] = path
    if args.candidate:
        paths["candidate"] = args.candidate.resolve(strict=True)
    modes = ["store", "cli"]
    if args.mcp:
        from importlib.metadata import version
        require(version("mcp") == "2.3.0", "use mcp==2.3.0 without -S")
        modes.append("mcp")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        builds = {key: identity(path, root) for key, path in paths.items()}
        candidate = builds.get("candidate", {}).get("version")
        version_ok = not args.candidate or candidate == "2.7.4"
        sys.path.insert(0, str(paths["272"]))
        cases, checks, mixed = {}, [], []
        for tag, stable in [("different_winner", False), ("same_winner", True)]:
            folder = root / tag
            folder.mkdir()
            policy = create(folder, stable)
            db = folder / "profile.db"
            initial = digest(db)
            case = cases[tag] = {}
            for mode in modes:
                result = case[mode] = await exercise(folder, paths, policy, mode, stable)
                checks.extend(c["ok"] for c in result["controls"].values())
                mixed.extend(result["mixed"].values())
                require(digest(db) == initial, f"database changed in {mode}")
            case["logical_db_unchanged"] = True
            case["transports_agree"] = all(case[m] == case["store"] for m in modes)
            checks.append(case["transports_agree"])
        ok = all(checks) and all(c["ok"] for c in mixed) and version_ok
        return dict(stage=args.stage, passed=ok, modes=modes, python=sys.version.split()[0],
                    mcp_version="2.3.0" if args.mcp else None, candidate_version=candidate,
                    version_ok=version_ok, controls_passed=all(checks), mixed_count=len(mixed),
                    rejected_count=sum(c["rejected"] for c in mixed),
                    all_mixed_rejected=all(c["rejected"] for c in mixed),
                    reproduced=args.stage == "before" and ok, builds=builds, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--stage", required=True, choices=["before", "after"])
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--mcp", action="store_true", help="also use MCP stdio (mcp==2.3.0, omit -S)")
    args = parser.parse_args()
    if (args.stage == "after") != bool(args.candidate):
        parser.error("--candidate is required only for --stage after")
    try:
        result = asyncio.run(run(args))
    except Exception as exc:
        print(json.dumps(dict(stage=args.stage, passed=False, execution_error=repr(exc)), indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return int(not result["passed"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        store_worker()
    else:
        raise SystemExit(main())
