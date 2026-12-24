"""Воспроизведение E2 вне H1. JS только локальный фиксированный код этого теста."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from audit import HERE, run, save, stage, utc, version


def cycle(root, invalid):
    stage(snapshot, root)
    (root / "echo.mjs").write_text("import {project} from './impl.mjs'; export const reflect = project;")
    (root / "impl.mjs").write_text("import {reflect} from './echo.mjs'; "
                                   + ("const unused=reflect; " if invalid else "")
                                   + "export function project(data){return data.a;}")
    schema = dict(type="object", required=["a"], properties={"a": dict(type="integer", minimum=0)})
    response = dict(description="ok", content={"application/json": dict(schema=schema)})
    spec = dict(openapi="3.1.0", info=dict(title="spec", version="100"),
                paths={"/echo": {"get": {"responses": {"200": response}}}})
    save(root / "openapi.json", spec)
    save(root / "targets.json", [dict(id="solo", module="echo.mjs", argument=0, export="reflect",
                                     input="GET /echo 200 application/json")])
    writer = run(root, ["reader.py"])
    reader = run(root, ["reader.py", "echo.mjs"]) if writer["stdout"].get("tasks") else None
    runtime = subprocess.run(["node", "--input-type=module", "-e",
                              "import {reflect} from './echo.mjs'; console.log(reflect({a:5}))"],
                             cwd=root, encoding="utf-8", capture_output=True, timeout=30)
    print("invalid", invalid, "preview.ready", writer["stdout"]["preview"]["ready"],
          "completion", reader and reader["stdout"].get("after", {}).get("completion"), "node", runtime.returncode)
    return dict(invalid=invalid, writer=writer, reader=reader,
                node=dict(command=runtime.args, exit=runtime.returncode, stdout=runtime.stdout, stderr=runtime.stderr))


if __name__ == "__main__":
    snapshot = Path(sys.argv[1])
    out = dict(utc=utc(), version=version(snapshot), rows=[])
    for invalid in [True, False]:
        with tempfile.TemporaryDirectory(prefix="cnH-cycle-") as directory:
            out["rows"].append(cycle(Path(directory), invalid))
    suffix = "-" + sys.argv[2] if len(sys.argv) > 2 else ""
    save(HERE / (snapshot.name + "-cycle" + suffix + ".json"), out)
