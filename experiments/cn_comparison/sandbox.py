"""Профили из белого списка. Копии содержат код одного адаптера, не репозиторий."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MODEL = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
NEXT = {"B6", "START", "B7", "B7-off"}


def packed(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def hashes(root, paths):
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in sorted(paths)}


def snapshot(root):
    paths = sorted((root / "continuum_next").rglob("*.py"))
    if not paths:
        raise ValueError("empty source snapshot")
    return digest(packed(hashes(root, paths)))


def environment(root):
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update({k: str(root) for k in ("USERPROFILE", "HOME", "TEMP", "TMP", "TMPDIR", "APPDATA",
                                      "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME")})
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_CEILING_DIRECTORIES=str(root.parent), ANONYMIZED_TELEMETRY="False",
               MEMPALACE_PALACE_PATH=str(root / "palace"), MEMPALACE_BACKEND="chroma",
               MEMPALACE_EMBEDDING_MODEL="minilm", MEMPALACE_EMBEDDING_DEVICE="cpu",
               RAYON_NUM_THREADS="1", OMP_NUM_THREADS="1")
    return env


def install_encoder(root, source):
    if digest(source.read_bytes()) != MODEL:
        raise ValueError("Chroma archive sha256 mismatch")
    cache = root / ".cache/chroma/onnx_models/all-MiniLM-L6-v2"
    with tarfile.open(source, "r:gz") as archive:
        for member in archive:
            if member.isfile():
                if not member.name.startswith("onnx/") or Path(member.name).parent != Path("onnx"):
                    raise ValueError("unexpected archive entry")
                target = cache / member.name
                target.parent.mkdir(exist_ok=True, parents=True)
                with target.open("xb") as file:
                    shutil.copyfileobj(archive.extractfile(member), file)


def prepare(root, arm, cfg):
    if arm == "B5":
        shutil.copyfile(HERE / "kage.cjs", root / "kage.cjs")
    else:
        shutil.copyfile(HERE / "worker.py", root / "worker.py")
    if arm == "B3":
        install_encoder(root, cfg.model_cache)
    if arm in NEXT:
        source = {"B6": cfg.base, "START": cfg.start}.get(arm, getattr(cfg, "candidate", REPO))
        for src in (source / "continuum_next").rglob("*.py"):
            target = root / "lib" / src.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        if arm == "B7":
            package = root / "lib/experiments/cn_experience"
            package.mkdir(parents=True)
            (package.parent / "__init__.py").touch()
            for name in ("__init__.py", "strategy.py"):
                shutil.copyfile(source / "experiments/cn_experience" / name, package / name)
            if cfg.ast:
                for name in ("tree_sitter", "tree_sitter_javascript", "tree_sitter_typescript"):
                    shutil.copytree(cfg.ast / name, root / "lib" / name,
                                    ignore=shutil.ignore_patterns("__pycache__"))


def invoke(root, cfg, arm, stage, module, **fields):
    req = dict(arm=arm, stage=stage, module=module, **fields)
    if arm == "B5":
        command = ["node", "kage.cjs", str(cfg.kage)]
    else:
        python = cfg.palace_python if arm in {"B3", "B4"} else sys.executable
        command = [python, "-B", "-I", "-X", "utf8", "worker.py"]
    remaining = getattr(cfg, "deadline", time.perf_counter() + 60) - time.perf_counter()
    proc = subprocess.run(command, cwd=root, env=environment(root), input=packed(req),
                          capture_output=True, timeout=min(remaining, 60))
    if proc.returncode:
        error = proc.stderr.decode("utf-8", "replace").replace(str(root), "<profile>")
        raise RuntimeError(f"{stage} exit {proc.returncode}: {error[-600:]}")
    return json.loads(proc.stdout)


def size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def ms(start):
    return round((time.perf_counter() - start) * 1000, 3)


def storage(root):
    return sum(size(root / path) for path in ("palace", ".agent_memory")) + sum(
        p.stat().st_size for p in root.iterdir()
        if p.is_file() and (p.name.startswith("test.db") or p.name in {
            "MEMORY.md", "verification.json", "watch.json", "continuum.contracts.json"
        }))
