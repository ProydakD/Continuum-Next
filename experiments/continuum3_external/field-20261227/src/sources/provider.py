"""Наблюдения на точных снимках. Кэшируются только код и манифест, никогда не ответы."""
from __future__ import annotations

import atexit
import importlib.util
import json
import os
import subprocess
import sys
import types
from copy import deepcopy
from functools import cache
from pathlib import Path
from unittest.mock import patch

from .snapshots import CACHE, SOURCES, digest, manifests


@cache
def _metadata(split):
    return {entry["family"]: entry for entry in manifests(split)}


def events(split="dev"):
    return [
        dict(family=family, split=split, role=meta["role"], **deepcopy(record))
        for family, meta in _metadata(split).items()
        for record in meta["events"]
    ]


@cache
def _snapshot(split, family, sha):
    expected = _metadata(split)[family]["files"][sha]
    root = CACHE / "snapshots" / family / sha
    if set(expected) != set(SOURCES[family][1:]):
        raise ValueError(f"Недостаточно исходников: {family}")
    for path, checksum in expected.items():
        if digest((root / path).read_bytes()) != checksum:
            raise ValueError(f"Изменён снимок {family} {sha}: {path}")
    return root


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@cache
def _functions(family, root):
    if family == "humanize":
        # В upstream __init__ импортирует генерируемую версию. Загружаем
        # непосредственно модули чистых функций и их оригинальный i18n.
        package = types.ModuleType("humanize")
        package.__path__ = [str(root / "src/humanize")]
        with patch.dict(sys.modules, {"humanize": package}):
            for name in ("i18n", "number", "filesize"):
                path = root / "src/humanize" / (name + ".py")
                setattr(package, name, _load("humanize." + name, path))
        return {"naturalsize": package.filesize.naturalsize, **{
            name: getattr(package.number, name)
            for name in ("metric", "intword", "fractional", "scientific")
        }}
    if family == "python-markdown2":
        with patch.dict(sys.modules):
            module = _load("_field_markdown2", root / "lib/markdown2.py")
        return {"markdown": module.markdown}
    raise ValueError(family)


_worker = None


def _node(family, path, inputs):
    global _worker
    if _worker is None:
        _worker = subprocess.Popen(
            ["node", Path(__file__).with_name("worker.cjs")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding="utf-8", cwd=CACHE,
            env={k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ},
        )
    request = dict(family=family, path=str(path), inputs=inputs)
    _worker.stdin.write(json.dumps(request, allow_nan=False) + "\n")
    _worker.stdin.flush()
    reply = _worker.stdout.readline()
    if not reply:
        raise RuntimeError(f"Node завершился: {_worker.poll()}")
    decoded = json.loads(reply)
    if "error" in decoded:
        raise ValueError(decoded["error"])
    return decoded["values"]


@atexit.register
def reset():
    """Холодная граница: чистая загрузка файлов и новый Node в следующем вызове."""
    global _worker
    if _worker is not None:
        _worker.stdin.close()
        _worker.wait(timeout=10)
        _worker.stdout.close()
        _worker = None
    _functions.cache_clear()
    _snapshot.cache_clear()
    _metadata.cache_clear()


def observe(record, side="before"):
    key = {"before": "old_sha", "after": "new_sha"}[side]
    family, inputs = record["family"], record["inputs"]
    root = _snapshot(record["split"], family, record[key])
    entry = SOURCES[family][2]
    if entry.endswith(".js"):
        values = _node(family, root / entry, inputs)
    else:
        methods = _functions(family, root)
        values = [methods[i["call"]](*i["args"], **i["kwargs"]) for i in inputs]
    if len(values) != len(inputs) or not all(isinstance(v, str) for v in values):
        raise ValueError("Нарушена форма данных клиента")
    return {"items": [{"slot": i, "value": str(v)} for i, v in enumerate(values)]}
