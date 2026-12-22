"""Ограниченный по времени протокол общения с локальным программным механизмом."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer

from .protocol import HERE, LIMITS, encode, require

ALLOWED = {"__future__", "collections", "copy", "dataclasses", "functools", "itertools", "json", "math",
           "operator", "public", "statistics", "typing"}


def validate(path):
    """Проверка контракта перед ручным просмотром. Это не изоляция недоверенного кода."""
    tree = ast.parse(path.read_bytes())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            require(all(n.name in ALLOWED for n in node.names), "non-public import")
        elif isinstance(node, ast.ImportFrom):
            require(not node.level and node.module in ALLOWED, "non-public import")
        elif isinstance(node, ast.Name):
            require(node.id not in {"open", "exec", "eval", "compile", "__import__", "globals", "locals",
                                    "input", "breakpoint"}, "forbidden operation")


class Participant:
    """Отдельный каталог на мир и вариант; новый модуль при каждом сбросе."""
    def __init__(self, path: Path | None, enabled=True):
        self.path, self.enabled = path, enabled
        self.temp = TemporaryDirectory()

    def __enter__(self):
        root = Path(self.temp.name)
        for file in ("worker.py", "public.py"):
            shutil.copyfile(HERE / file, root / file)
        if self.path:
            validate(self.path)
            shutil.copyfile(self.path, root / "solution.py")
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "LANG"}}
        env.update(HOME=str(root), USERPROFILE=str(root), TMP=str(root), TEMP=str(root))
        self.process = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "worker.py"], cwd=root,
                                        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.timer = Timer(LIMITS["wall_per_world_seconds"], self.process.kill)
        self.timer.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.timer.cancel()
        try:
            self.process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.communicate()
        finally:
            self.temp.cleanup()

    def session(self):
        new = True

        def call(method, **args):
            nonlocal new
            request = dict(method=method, args=args, reset=new or method == "read", limits=LIMITS,
                           plugin=bool(self.path), enabled=self.enabled)
            self.process.stdin.write(encode(request) + "\n")
            self.process.stdin.flush()
            new = False
            line = self.process.stdout.readline(2 * LIMITS["max_reply_bytes"])
            if not line:
                reason = self.process.stderr.read().splitlines()
                raise ValueError("worker failed: " + (reason[-1][:160] if reason else "timeout"))
            result = json.loads(line)
            require(result["input_bytes"] == len(encode(args).encode()), "worker input drift")
            return result
        return call
