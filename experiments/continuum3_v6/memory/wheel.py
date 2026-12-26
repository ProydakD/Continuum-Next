"""Проверка происхождения штатного Store в отдельном процессе исследования."""

from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from pathlib import Path
import sys
import zipfile


_ROOT = Path(__file__).resolve().parents[3]
_DEV = _ROOT / "artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl"
_DEV_SHA = "59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3"
_TARGET_SHA = "49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b"


@lru_cache(maxsize=1)
def _load(archive, size, mtime_ns):
    # Один неизменяемый артефакт на процесс; не выгружать чужой пакет из sys.modules.
    digest = sha256(archive.read_bytes()).hexdigest()
    if digest not in (_DEV_SHA, _TARGET_SHA):
        raise RuntimeError("unrecognized Continuum Next wheel SHA-256")
    version = "2.7.2" if digest == _DEV_SHA else "2.7.3"
    if archive.name != f"continuum_next-{version}-py3-none-any.whl":
        raise RuntimeError("expected verified 2.7.2 development wheel or a 2.7.3 wheel")
    with zipfile.ZipFile(archive) as source:
        if source.testzip():
            raise RuntimeError("wheel CRC mismatch")
        if len(set(source.namelist())) != len(source.namelist()):
            raise RuntimeError("ambiguous wheel entries")
        hashes = {name: sha256(source.read(name)).hexdigest() for name in source.namelist()
                  if name.startswith("continuum_next/") and name.endswith(".py")}
    if not {"continuum_next/__init__.py", "continuum_next/store.py"} <= hashes.keys():
        raise RuntimeError("wheel lacks Store")
    sys.path.insert(0, str(archive))
    try:
        core = import_module("continuum_next")
        if core.__version__ != version:
            raise RuntimeError("unexpected continuum_next version; start a fresh interpreter")
        for name, module in tuple(sys.modules.items()):
            if name == "continuum_next" or name.startswith("continuum_next."):
                if not Path(module.__file__).is_relative_to(archive):
                    raise RuntimeError(f"{name} imported outside wheel; start a fresh interpreter")
        if core.Store is not sys.modules["continuum_next.store"].Store:
            raise RuntimeError("Store not from continuum_next.store")
        return core, dict(version=version, filename=archive.name, sha256=digest,
                          origin=Path(core.__file__).relative_to(archive).as_posix(),
                          module_hashes=hashes)
    finally:
        sys.path.pop(0)


def _runtime(wheel):
    path = (_DEV if wheel is None else Path(wheel)).resolve(strict=True)
    stat = path.stat()
    return _load(path, stat.st_size, stat.st_mtime_ns)


def load_store(wheel=None):
    """Без явного wheel доступен исключительно прежний принятый dev-стенд 2.7.2."""
    return _runtime(wheel)[0]


def provenance(wheel=None):
    info = _runtime(wheel)[1]
    return {**info, "module_hashes": dict(info["module_hashes"])}
