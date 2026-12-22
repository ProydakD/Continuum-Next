"""Изоляция данных исследователя, не песочница для недоверенного кода."""
import ast
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer

from .codec import HERE, require, wire

ALLOWED = {"__future__", "collections", "copy", "functools", "itertools", "json", "math",
           "operator", "public", "statistics", "typing"}


def validate(path):
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            require(all(n.name in ALLOWED for n in node.names), "nonpublic import")
        elif isinstance(node, ast.ImportFrom):
            require(not node.level and node.module in ALLOWED, "nonpublic import")
        elif isinstance(node, ast.Name):
            require(node.id not in {"open", "exec", "eval", "compile", "__import__", "globals",
                                    "locals", "input", "breakpoint"}, "outside API")


@contextmanager
def worker(author=None):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for file in ("public.py", "worker.py", "policies.py"):
            shutil.copyfile(HERE / file, root / file)
        if author:
            path = HERE / author / "solution.py"
            validate(path)
            shutil.copyfile(path, root / "solution.py")
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "LANG"}}
        env.update(HOME=tmp, USERPROFILE=tmp, TMP=tmp, TEMP=tmp)
        with subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", "worker.py"],
                              cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, encoding="utf-8") as process:
            timer = Timer(180, process.kill)
            timer.start()

            def call(method, args, policy, draw):
                request = dict(method=method, args=args, enabled=not policy.endswith("_off"),
                               policy="plugin" if author else policy, draw=draw if policy == "random" else None)
                process.stdin.write(wire(request) + "\n")
                process.stdin.flush()
                line = process.stdout.readline(20000)
                if not line:
                    raise RuntimeError("participant stopped: " + process.stderr.read()[-320:])
                result = json.loads(line)
                require(len(wire(args).encode()) == result["input_bytes"], "participant input drift")
                return result

            call.pid = process.pid
            try:
                yield call
            finally:
                timer.cancel()
                try:
                    process.communicate(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
