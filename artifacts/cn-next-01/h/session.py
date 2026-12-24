"""Клиенты, которым из контроллера не переданы ID задач."""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys

from reader import DB, WATCH, SCOPE, connect
from continuum_next import ConflictError, Store

QUERY = "bay/counter.mjs"
FILTER = dict(query=QUERY, strict=True, for_use=True, require_match=True, **SCOPE)


def safe(call):
    try:
        return call()
    except (ConflictError, ValueError, KeyError) as err:
        return dict(error=type(err).__name__, reason=str(err))


def fingerprint():
    import hashlib
    with sqlite3.connect(DB) as con:
        return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()


def read():
    s = connect("reader")
    ctx = s.context(**FILTER)
    step = s.next_step(query=QUERY, **SCOPE)
    key = step["task"]["task_id"]
    out = dict(context=ctx, step=step, brief=s.brief(key, **SCOPE), selection=s.select(key, ["client"], **SCOPE),
               context_full=s.context(full_scan=True, **FILTER),
               negative=s.next_step(query="bay/not-here.mjs", **SCOPE),
               win=s.next_step(query=QUERY.replace("/", "\\"), **SCOPE),
               caps=s.next_step(query=QUERY.upper(), **SCOPE),
               relaxed=s.next_step(query=QUERY.upper(), case_sensitive=False, **SCOPE),
               mismatched=s.context(query=QUERY, for_use=True, version="v1", conditions="other"),
               history=s.handoff(key, revision=3), now=s.handoff(key), checksum=fingerprint())
    out["without_watch"] = Store(DB, create=False).context(**FILTER)
    return out


def restore():
    s = connect("reader")
    top = s.context(**FILTER)["matches"][0]
    key = top["task_id"]
    lease = s.claim_task(key, expected_revision=top["revision"])
    obs = next(e for e in s.handoff(key)["evidence"] if e["id"] == "obs.schema")
    observed = next(row["observed"] for row in s.watch.observe() if row["source"] == obs["source"])
    before = fingerprint()
    empty = safe(lambda: s.finish_task(key, "empty", expected_revision=lease["revision"],
                                       conclusions=[], **SCOPE))
    unrelated = safe(lambda: s.finish_task(key, "partial", expected_revision=lease["revision"],
                                           conclusions=["schema"], **SCOPE))
    failed = safe(lambda: s.finish_task(key, "rollback only", expected_revision=lease["revision"],
                                       conclusions=["client"], **SCOPE))
    after = fingerprint()
    verification = s.verify_source(key, "obs.schema", reason="Fresh live measurement",
                                   expected_revision=lease["revision"], conditions="local", **observed)
    active = s.context(**FILTER)
    completed = safe(lambda: s.finish_task(key, "Confirmed", expected_revision=verification["revision"],
                                           conclusions=["client"], **SCOPE))
    return dict(first=top, lease=lease, empty=empty, partial=unrelated, stale=failed,
                hashes=[before, after], verification=verification, active=active, completed=completed,
                audit=s.audit(), reopened=connect("verifier").get_task(key))


async def stdio():
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client, StdioServerParameters
    cmd = ["-B", "-X", "utf8", "-m", "continuum_next", "--actor", "reader",
           "--db", str(DB), "--watch", str(WATCH), "--strict", "serve"]
    args = StdioServerParameters(command=sys.executable, args=cmd, cwd=str(Path.cwd()), env=dict(os.environ))
    async with stdio_client(args) as channels:
        async with ClientSession(*channels) as client:
            info = await client.initialize()
            out = dict(cmd=cmd, protocol=info.protocol_version)
            async def tool(name, args):
                result = await client.call_tool("continuum_" + name, args)
                return result.model_dump(by_alias=True, exclude_none=True, mode="json")
            out["step"] = await tool("next_step", dict(query=QUERY, max_bytes=2048, **SCOPE))
            out["context"] = await tool("context", FILTER)
            hit = json.loads(out["step"]["content"][0]["text"])["task"]
            k = dict(task_id=hit["task_id"])
            out["brief"] = await tool("brief", dict(**k, strict=True, **SCOPE))
            out["claim"] = await tool("claim_task", dict(**k, expected_revision=hit["revision"]))
            claimed = json.loads(out["claim"]["content"][0]["text"])["task"]
            out["before"] = fingerprint()
            out["finish"] = await tool("finish_task", dict(**k, expected_revision=claimed["revision"],
                                                           result="Review", conclusions=["client"], **SCOPE))
            out["after"] = fingerprint()
            out["release"] = await tool("checkpoint_task", dict(**k, expected_revision=claimed["revision"],
                                                                result="Pending", next_step="Recheck schema"))
            return out


def scan(confirm):
    s = connect("review")
    before = fingerprint()
    result = safe(lambda: s.scan(confirm=confirm))
    return dict(response=result, before=before, after=fingerprint())


op = sys.argv[1]
if op == "mcp":
    result = asyncio.run(stdio())
elif op == "read":
    result = read()
elif op == "restore":
    result = restore()
elif op == "scan":
    result = scan(sys.argv[2] if len(sys.argv) > 2 else None)
else:
    raise ValueError(op)
print(json.dumps(result, ensure_ascii=False))
