"""Один автономный профиль на (режим, проект, ветвь), перезапуск с тем же диском."""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path

from experiments.cn_comparison import sandbox
from experiments.cn_comparison.sandbox import NEXT, REPO, environment, packed

HERE = Path(__file__).parent
EXPERIENCE = REPO / "experiments/cn_experience"


def source_subset(filename, names):
    """Только разрешённые функции читателя. Не копируем генератор, эталоны и функцию trial."""
    source = (EXPERIENCE / filename).read_text(encoding="utf-8")
    syntax = ast.parse(source)
    parts = {s.name: ast.unparse(s) for s in syntax.body if isinstance(s, (ast.ClassDef, ast.FunctionDef))}
    return "\n\n".join(parts[name] for name in names)


def visible_source(arm):
    prefix = "from dataclasses import dataclass\nimport json\n"
    if arm in NEXT:
        prefix += "from continuum_next import planning\n"
    if arm == "B7":
        prefix += "from experiments.cn_experience import advise\n"
    definitions = source_subset("history.py", ["Task", "source"])
    choices = source_subset("trial.py", ["wire", "current", "packet", "note_rank", "read"])
    return prefix + "METHODS = ('cache','queue','disk')\n" + definitions + "\n" + choices + "\n"


def install(root, arm, cfg):
    root.mkdir()
    if arm in NEXT:
        sandbox.prepare(root, arm, cfg)
        if sandbox.snapshot(root / "lib") != cfg.arms[arm]:
            raise RuntimeError("Next snapshot mismatch")
    else:
        shutil.copyfile(sandbox.HERE / "worker.py", root / "worker.py")
    if arm == "B5":
        shutil.copyfile(HERE / "journal.cjs", root / "journal.cjs")
    shutil.copyfile(HERE / "reader.py", root / "reader.py")
    (root / "visible.py").write_bytes(visible_source(arm).encode())


class Process:
    def __init__(self, root, arm, cfg, module):
        self.root, self.arm, self.cfg, self.module = root, arm, cfg, module
        self.proc = None
        self.reader = ThreadPoolExecutor(max_workers=1)

    def start(self):
        if not self.root.exists():
            install(self.root, self.arm, self.cfg)
        env = environment(self.root)
        env.update(MEMPALACE_BACKEND="sqlite_exact", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        python = self.cfg.palace_python if self.arm == "B3" else sys.executable
        with (self.root / "process.err").open("ab") as log:
            self.proc = subprocess.Popen([python, "-B", "-I", "-X", "utf8", "reader.py"],
                                         cwd=self.root, env=env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=log)
        self.call(arm=self.arm, module=self.module, kage=str(self.cfg.kage) if self.arm == "B5" else None)

    def call(self, **payload):
        self.proc.stdin.write(packed(payload) + b"\n")
        self.proc.stdin.flush()
        try:
            raw = self.reader.submit(self.proc.stdout.readline).result(timeout=min(
                45, max(0, self.cfg.deadline - time.perf_counter())))
        except TimeoutError:
            self.proc.kill()
            raise
        if not raw:
            error = (self.root / "process.err").read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"reader exited: {error[-350:]}".replace(str(self.root), "<profile>"))
        result = json.loads(raw)
        if "error" in result:
            raise RuntimeError(result["error"].replace(str(self.root), "<profile>"))
        return result["result"]

    def stop(self):
        if self.proc is None:
            return
        proc, self.proc = self.proc, None
        proc.stdin.close()
        try:
            status = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
        finally:
            proc.stdout.close()
        if status:
            raise RuntimeError(f"reader {self.arm} exit {status}")

    def close(self):
        try:
            self.stop()
        finally:
            self.reader.shutdown()
