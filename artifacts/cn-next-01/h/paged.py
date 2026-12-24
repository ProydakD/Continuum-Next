"""Новая проверка второго тура: 65 полей и несовместимые утверждения в MCP scan."""
from pathlib import Path
import tempfile
import gzip
import json
import sys
import shutil


async def exercise():
    from continuum_next.mcp_server import build_server
    from mcp.server.mcpserver.exceptions import ToolError
    from reader import DB, WATCH, connect

    names = [f"height{n}" for n in range(65)]
    columns = {key: {"type": "integer", "minimum": 0} for key in names}
    schema = dict(type="object", required=names, properties=columns)
    response = dict(description="accepted", content={"application/json": {"schema": schema}})
    contract = dict(openapi="3.1.0", info=dict(title="cells", version="initial"),
                    paths={"/cells": {"get": {"responses": {"200": response}}}})
    path = Path("schema.json")
    def write():
        path.write_bytes(json.dumps(contract).encode())
    write()
    def source(name, assertion):
        return dict(kind="openapi", path="schema.json", source=name + ":" + assertion, conditions="local",
                    operation="GET /cells 200 application/json", property=[name], assertion=assertion)
    sources = [source(name, "nonnegative_integer") for name in names]
    sources += [source(names[-1], op) for op in ("zero_allowed", "zero_forbidden")]
    WATCH.write_bytes(json.dumps(dict(workspace="lab", sources=sources)).encode())
    store = connect("observer")
    local = store.scan()
    out = dict(initial=local, initial_stats=store.watch.stats)
    server = build_server(DB, "lab", actor="remote", watch=WATCH, strict=True)
    async def page(offset=0, digest=None):
        args = dict(offset=offset)
        if digest:
            args["digest"] = digest
        p = await server.call_tool("continuum_scan", args)
        return p.model_dump(by_alias=True, exclude_none=True, mode="json")
    old = await page()
    first = old["structuredContent"]
    out["before"] = old
    columns[names[-1]]["minimum"] = 1
    write()
    try:
        out["rejected"] = await page(first["next_offset"], first["digest"])
    except ToolError as exc:
        if "review changed" not in str(exc):
            raise
        out["rejected"] = {"isError": True, "message": str(exc)}
    after = out["current"] = store.scan()
    out["stats"] = store.watch.stats
    pages = out["pages"] = []
    offset = 0
    digest = None
    while offset is not None:
        part = await page(offset, digest)
        if part.get("isError"):
            raise ValueError(part["content"])
        row = part["structuredContent"]
        if digest is not None and row["digest"] != digest:
            raise ValueError("cursor digest changed")
        digest = row["digest"]
        pages.append(row)
        if len(pages) > 30 or (row["next_offset"] is not None and row["next_offset"] <= offset):
            raise ValueError("non-advancing cursor")
        offset = row["next_offset"]
    out["same"] = {field: [entry for page in pages for entry in page[field]] == after[field]
                   for field in first["totals"]}
    out["counts"] = [sum(len(p[k]) for k in first["totals"]) for p in pages]
    return out


if __name__ == "__main__":
    if len(sys.argv) == 1:
        import asyncio
        print(json.dumps(asyncio.run(exercise())))
    else:
        from audit import HERE, packed, run, stage, version, utc
        snapshot = Path(sys.argv[1])
        out = dict(utc=utc(), version=version(snapshot))
        with tempfile.TemporaryDirectory(prefix="cnH-scan-") as directory:
            cwd = Path(directory)
            stage(snapshot, cwd)
            shutil.copyfile(__file__, cwd / "paged.py")
            out["process"] = p = run(cwd, ["paged.py"])
        with gzip.open(HERE / (sys.argv[2] + ".json.gz"), "xb") as file:
            file.write(packed(out) + b"\n")
        print(p["exit"],p["stderr"])
        if p["exit"] == 0:
            data = p["stdout"]
            print(data["same"], data["counts"], data["initial_stats"], data["stats"], data["rejected"]["isError"])
            for state in ("initial", "current"):
                print(state, [row["reason"] for row in data[state]["signals"][-3:]])
