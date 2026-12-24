"""CLI регистрирует группу. Новые процессы Python и MCP читают по пути, без ID."""
from pathlib import Path
import tempfile
import time
import shutil
import sys
import gzip

from audit import HERE, packed, run, stage, save, sha, version, utc


def flow(root, snapshot, out):
    stage(snapshot, root)
    shutil.copyfile(HERE / "session.py", root / "session.py")
    for folder in ["bay", "kiosk"]:
        (root / folder).mkdir()
    sources = {
        "bay/counter.mjs": "import {count as size} from './api.mjs'; export const check = packet=>size(packet);",
        "bay/api.mjs": "export {level as count} from './detail.mjs';",
        "bay/detail.mjs": "export function level({rack:{top:row}}) { return row['stock-units']; }",
        "kiosk/counter.mjs": "export const check = packet=>packet.reserve;"
    }
    for path, code in sources.items():
        (root / path).write_text(code)
    targets = [dict(id="entry" + str(i), module=k + "/counter.mjs", argument=0, export="check",
                    input="POST /sites/{zone} 202 application/json") for i, k in enumerate(["bay", "kiosk"])]
    save(root / "targets.json", targets)
    def obj(k, item):
        return dict(type="object", required=[k], properties={k: item})
    schema = obj("rack", obj("top", obj("stock-units", {"$ref": "#/components/schemas/Count"})))
    schema["required"].append("reserve")
    schema["properties"]["reserve"] = {"type": "integer", "minimum": 1}
    response = dict(description="ok", content={"application/json": dict(schema=schema)})
    amount = dict(type="integer", minimum=0)
    spec = dict(openapi="3.1.0", info=dict(title="stock", version="101"),
                paths={"/sites/{zone}": {"post": {"responses": {"202": response}}}},
                components=dict(schemas=dict(Count={"$ref": "#/components/schemas/Units"}, Units=amount)))
    path = root / "openapi.json"
    def change(n):
        amount["minimum"] = n
        path.write_bytes(packed(spec))
    change(0)
    out.update(sources=sources, targets=targets, inputs=packed(spec).decode())
    def call(key, *args):
        p = out["records"][key] = run(root, list(args))
        print(key, p["exit"], p["stderr"][-400:], flush=True)
        return p["stdout"]
    args = ["-m", "continuum_next", "--actor", "reader", "--db", "state.sqlite3", "--json"]
    watch = ["--watch", "continuum.contracts.json", "--strict"]
    scope = ["--version", "v1", "--conditions", "local"]
    cmd = ["contracts", ".", "--targets", "targets.json", *scope]
    preview = call("preview", *args, *cmd)
    out["preview_no_write"] = not (root / "state.sqlite3").exists()
    change(2)
    call("outdated", *args, *cmd, "--confirm", preview["digest"])
    out["after_rejection_no_write"] = not (root / "state.sqlite3").exists()
    change(0)
    for k in ["accept", "retry"]:
        call(k, *args, *cmd, "--confirm", preview["digest"])
    call("clean", "session.py", "read")
    change(-2)
    call("changed", "session.py", "read")
    call("stdio", "session.py", "mcp")
    step = call("step_cli", *args, *watch, "next-step", "bay/counter.mjs", *scope)
    claim = call("lease", *args, *watch, "claim", step["task"]["task_id"], "--rev", str(step["task"]["revision"]))
    if isinstance(claim, dict):
        k = step["task"]["task_id"]
        rev = str(claim["revision"])
        call("refuse", *args, *watch, "finish", k, "--rev", rev, "--result", "Checked", "--conclusion", "client", *scope)
        call("release", *args, *watch, "save", k, "--rev", rev, "--result", "Recheck", "--next", "Watch")
    prior = call("review", "session.py", "scan")
    change(-3)
    call("stale", "session.py", "scan", prior["response"]["digest"])
    live = call("fresh", "session.py", "scan")
    for k in ["confirm", "repeat"]:
        call(k, "session.py", "scan", live["response"]["digest"])
    change(0)
    first = call("rollback_review", "session.py", "scan")
    call("accept_return", "session.py", "scan", first["response"]["digest"])
    call("rollback", "session.py", "read")
    call("remeasure", "session.py", "restore")
    call("done", "session.py", "read")
    (root / "bay/detail.mjs").write_text("export function level(item) { return item.discount; }")
    call("js_drift", "session.py", "read")
    path.write_text("{")
    call("incomplete", "session.py", "read")
    out["db_bytes"] = sum(f.stat().st_size for f in root.glob("state.sqlite3*"))


if __name__ == "__main__":
    snapshot = Path(sys.argv[1])
    start = time.perf_counter()
    out = dict(utc=utc(), version=version(snapshot), records={}, model_calls=0, usd=0,
               scripts={k: sha((HERE / k).read_bytes()) for k in ("flow.py", "session.py", "reader.py", "audit.py")})
    with tempfile.TemporaryDirectory(prefix="cnH-flow-") as directory:
        try:
            flow(Path(directory), snapshot, out)
        finally:
            out["elapsed"] = round(time.perf_counter()-start, 3)
            with gzip.open(HERE / (sys.argv[2] + ".json.gz"), "xb") as file:
                file.write(packed(out) + b"\n")
