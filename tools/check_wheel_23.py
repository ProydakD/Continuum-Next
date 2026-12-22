"""Запускать python -I из чистого venv с установленным wheel[mcp]."""
from __future__ import annotations

import asyncio
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import continuum_next
from mcp import Client, StdioServerParameters


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


async def verify(root):
    main, exp, home = root / "main", root / "experiment", root / "profile"
    main.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(root / "nohooks"),
                        *args], cwd=main, check=True, capture_output=True, timeout=30)

    original = b'{"quantity":"integer"}'
    (main / "schema.json").write_bytes(original)
    git("init", "-b", "main")
    git("add", ".")
    git("commit", "-m", "v1")
    git("worktree", "add", "-b", "experiment", str(exp))
    base = ["-I", "-B", "-m", "continuum_next", "--auto", "--home", str(home), "--json"]

    def cli(cwd, *args):
        raw = subprocess.check_output([sys.executable, *base, *args], cwd=cwd, timeout=30)
        return json.loads(raw)

    project = cli(main, "project")
    manifest = json.dumps(dict(workspace=project["workspace"], sources=[
        dict(kind="file", path="schema.json", source="api", conditions="dev")])).encode()
    bindings = home / "bindings"
    bindings.mkdir(parents=True)
    (bindings / (project["project_id"] + ".watch.json")).write_bytes(manifest)
    (bindings / (project["project_id"] + ".json")).write_text(json.dumps(dict(
        schema=1, strict=True, watch_sha256=sha256(manifest).hexdigest())), encoding="utf-8")
    measured = sha256(original).hexdigest()
    note = cli(main, "remember", "Quantity", "--text", "Use integer", "--source", "api",
               "--conditions", "dev", "--sha256", measured, "--observation", "read schema", "--complete-basis")
    key = note["task_id"]
    cli(main, "--actor", "test", "publish-rule", "numeric", "--rev", "0", "--kind", "business",
        "--text", "Integer", "--scope", "orders", "--source", "api", "--reason", "schema",
        "--sha256", measured, "--conditions", "dev", "--complete-basis")
    (exp / "schema.json").write_bytes(b'{"quantity":"string"}')

    def session(cwd):
        return Client(StdioServerParameters(command=sys.executable, cwd=cwd, args=[*base, "serve"]),
                      mode="legacy", read_timeout_seconds=45)

    async def call(client, tool, **fields):
        result = await client.call_tool("continuum_" + tool, fields)
        check(not result.is_error, tool + ": " + str(result.content)[:300])
        return result.structured_content

    async def action(client):
        row = await call(client, "context", task_id=key, for_use=True)
        return row["matches"][0]["claims"][0]["action"]

    async with session(exp) as a, session(main) as b:
        tools = (await b.list_tools()).tools
        check((await call(b, "project"))["strict"], "profile")
        check((await action(a), await action(b)) == ("recheck", "use"), "pending")
        preview = await call(a, "scan")
        check(preview == {**cli(exp, "scan"), "next_offset": None}, "CLI/MCP plan mismatch")
        brief = await call(a, "brief", task_id=key)
        check(brief["warnings"] and "Use integer" not in str(brief), "brief")
        plan = await call(a, "recheck_plan")
        # У правила своя тематическая область; не склеиваем её с обычной заметкой.
        check(sorted(row["affected_count"] for row in plan["checks"]) == [1, 1], "plan")
        check(cli(exp, "recheck-plan")["snapshot"] == plan["snapshot"], "plan snapshot")
        check(cli(exp, "brief", key) == brief, "brief snapshot")
        for status in ("applied", "repeated"):
            check((await call(a, "confirm_scan", digest=preview["digest"]))["status"] == status, status)
        check((await action(a), await action(b)) == ("recheck", "use"), "local")
        check((await call(b, "rules"))["rules"][0]["current"], "rule in main")
        check(not (await call(a, "rules"))["rules"][0]["current"], "rule in experiment")
        broad = await call(a, "scan", review_scope="project")
        check(broad["affected_tasks"] == 2, "broader preview")
        await call(a, "confirm_scan", review_scope="project", digest=broad["digest"])
        check(await action(b) == "recheck", "project")
    audit = cli(main, "audit", "--diagnostics")
    check(audit["index_ready"] and audit["events"] == 8, "audit")
    return dict(version=version("continuum-next"), mcp=version("mcp"), tools=len(tools),
                sessions=2, events=audit["events"], schema=audit["schema_version"], status="passed")


if __name__ == "__main__":
    check(Path(continuum_next.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "not installed")
    check(sys.prefix != sys.base_prefix and sys.flags.isolated, "use a venv and python -I")
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(asyncio.run(verify(Path(work).resolve()))))
