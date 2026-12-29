"""Запускать только внутри изолированного Linux. Никаких операций на хосте."""
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import traceback


def emit(stage, **fields):
    print(json.dumps(dict(stage=stage, **fields), sort_keys=True, separators=(",", ":")))


def checked_import(name, root):
    module = importlib.import_module(name)
    assert Path(module.__file__).resolve().is_relative_to(root)
    return module


def load_error(exc, root):
    causes = []
    observed = set()
    while exc is not None and id(exc) not in observed:
        observed.add(id(exc))
        name = getattr(exc, "name", None)
        frames = []
        for step in traceback.extract_tb(exc.__traceback__):
            path = Path(step.filename)
            if path.is_relative_to(root):
                frames.append([path.relative_to(root).as_posix(), step.lineno])
        causes.append(dict(exception=type(exc).__name__, missing=name, frames=frames))
        exc = exc.__cause__ or exc.__context__
    native = any(
        item["exception"] == "ModuleNotFoundError"
        and item["missing"] == "pandas._libs.pandas_parser"
        and ["pandas/_libs/__init__.py", 16] in item["frames"]
        for item in causes
    )
    emit("blocked_own_extension" if native else "blocked_other", errors=causes)


def main():
    assert sys.platform == "linux" and os.getuid() == 65534 and sys.flags.isolated
    assert sys.version_info[:3] == (3, 12, 0) and sys.flags.no_site and sys.flags.dont_write_bytecode
    directory = Path.cwd()
    mode = sys.argv[1]
    if mode != "module":
        deps = Path("/tool/deps")
        sys.path.insert(0, str(deps))
        versions = {k: checked_import(k, deps).__version__ for k in ("numpy", "dateutil", "pytz", "tzdata", "six")}
        assert versions == {"numpy": "1.26.1", "dateutil": "2.8.2", "pytz": "2023.3.post1",
                            "tzdata": "2023.3", "six": "1.16.0"}
    assert importlib.util.find_spec("pandas") is None and "pandas" not in sys.modules
    if mode == "control":
        np = sys.modules["numpy"]
        assert np.arange(4).reshape(2, 2).sum(axis=0).tolist() == [2, 4]
        emit("environment_ok", python=sys.version.split()[0], versions=versions, no_pandas=True)
        return
    assert mode in ("package", "module")
    package = directory / "src"
    target = package / sys.argv[2]
    assert target.is_relative_to(package) and hashlib.sha256(target.read_bytes()).hexdigest() == sys.argv[3]
    standalone = mode == "module"
    sys.path.insert(0, str(target.parent if standalone else package))
    try:
        project = checked_import(target.stem if standalone else "pandas", package)
    except Exception as exc:
        load_error(exc, package)
        return
    if standalone:
        assert Path(project.__file__).resolve() == target and "pandas" not in sys.modules
    else:
        assert Path(project.__file__).resolve() == package / "pandas/__init__.py"
    sys.path.insert(0, str(directory))
    judge = checked_import("judge", directory)
    try:
        checks = judge.measure(project)
    except Exception as exc:
        emit("api_exception_unvalidated", exception=type(exc).__name__)
        return
    assert "semantic" in checks and all(type(value) is bool for value in checks.values())
    if not standalone:
        owner = sys.modules[".".join(target.relative_to(package).with_suffix("").parts)]
        assert Path(owner.__file__).resolve() == target
    emit("measured", checks=checks, source_sha256=sys.argv[3])


if __name__ == "__main__":
    main()
