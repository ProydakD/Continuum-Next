"""Общие утилиты лаборатории, без сетевого исполнения."""

import json
import os
import shutil
import subprocess
import sys
from hashlib import sha256
from importlib import import_module
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = "journey-postage"
BRANCHES = ("FULL", "SQL", "EMPTY")
PORTS = ("jade", "cobalt", "ember")
GENERATION = 9


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(content)


def sibling(name):
    prefix, dot, _ = __package__.rpartition(".")
    return import_module(prefix + dot + name)


def journal(branch, path):
    check(branch in BRANCHES, "branch")
    return sibling("memory" if branch == "FULL" else "sql").Journal(path)


def environment():
    keep = ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "TMP", "TEMP")
    return {key: os.environ[key] for key in keep if key in os.environ}


def execute(cmd, *, root, payload=b"", python=False):
    env = environment()
    if python:
        env["PYTHONPATH"] = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, cwd=root, env=env) as process:
        out, err = process.communicate(payload)
        if process.returncode:
            raise RuntimeError(f"{cmd[0]} exit={process.returncode}: {err.decode('utf-8', 'replace')}")
        return process.pid, out, err


def worker(module, args, root, payload=None):
    cmd = [sys.executable, "-B", "-s", "-X", "utf8", "-m", __package__ + "." + module, *args]
    pid, out, err = execute(cmd, root=root, python=True, payload=canonical(payload))
    check(not err, "worker stderr: " + err.decode("utf-8", "replace"))
    result = json.loads(out)
    check(result["pid"] == pid and result["parent"] == os.getpid(), "worker identity")
    return result


def node(*args):
    executable = shutil.which("node")
    check(executable, "Node.js is required")
    _, out, err = execute([executable, *args], root=HERE)
    check(not err, "unexpected Node.js stderr")
    return json.loads(out)
