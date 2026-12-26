"""Новая одноразовая среда для каждой сохранённой пробы на проверенном JS."""

import subprocess
from datetime import datetime, timezone
from time import perf_counter_ns

from .snapshots import digest, read, snapshot

IMAGE = "node@sha256:4e6b70dd6cbfc88c8157ba19aa3d9f9cce6ba4703576d55459e45efcbc9c5f5d"


def command(source, probe):
    mode = read(source / "package.json")["type"]
    setup = ("import * as lib from './index.js';" if mode == "module"
             else "const lib = require('./index.js');")
    script = f"{setup}\nconsole.log(JSON.stringify({probe}));"
    return [
        "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
        "--user=1000:1000", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--pids-limit=64", "--memory=256m", "--cpus=1", "--env=HOME=/tmp",
        "--mount", "type=bind,src={tree},dst=/app,readonly", "--workdir=/app",
        IMAGE, "node", f"--input-type={mode}", "-e", script,
    ]


def measure(source, probe):
    # Не запускать на стороннем URL или экспорте без предварительной проверки.
    tree = snapshot(source)
    args = command(source, probe)
    stamp = datetime.now(timezone.utc).isoformat()
    start = perf_counter_ns()
    run = subprocess.run([arg.replace("{tree}", str(source.resolve())) for arg in args],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return {
        "at": stamp, "wall_ns": perf_counter_ns() - start, "tree": tree, "args": args,
        "probe_sha256": digest(probe.encode()), "exit": run.returncode,
        "stdout": run.stdout.decode(), "stderr": run.stderr.decode(),
    }
