"""Добавления из истории пакета и цена наблюдения за его рабочей копией."""
from io import BytesIO
from pathlib import Path, PurePosixPath
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

from continuum_next.ledger import canonical
from continuum_next.watch import Watch

BASE = "dbf6f7972613949132f327eb05b3c7e536c7f969"
PACKAGE = "continuum_next"


def modules(revision):
    raw = subprocess.check_output(["git", "archive", "--format=zip", revision, PACKAGE])
    with ZipFile(BytesIO(raw)) as archive:
        return {p.name: archive.read(str(p)) for p in map(PurePosixPath, archive.namelist())
                if p.parent == PurePosixPath(PACKAGE) and p.suffix == ".py"}


def prepare(root, files):
    directory = root / PACKAGE
    directory.mkdir()
    sources = []
    for name, body in sorted(files.items()):
        (directory / name).write_bytes(body)
        sources.append(dict(kind="file", path=f"{PACKAGE}/{name}", source=name, conditions="local"))
    group = dict(kind="fileset", path=PACKAGE, pattern="*.py", source="modules", conditions="local")
    return {"file": Watch.preview(root, dict(workspace="lab", sources=sources)),
            "fileset": Watch.preview(root, dict(workspace="lab", sources=[group]))}


def signals(watch):
    result = watch.observe()
    assert all(row["state"] == "measured" for row in result)
    return result


def additions():
    history = subprocess.check_output(["git", "log", "--first-parent", "--diff-filter=A", "-8", "--format=%H",
                                       BASE, "--", f"{PACKAGE}/*.py"], text=True)
    for revision in history.splitlines():
        before = modules(revision + "^1")
        after = modules(revision)
        added = after.keys() - before.keys()
        assert added
        with TemporaryDirectory() as work:
            root = Path(work)
            watches = prepare(root, before)
            original = {name: signals(watch) for name, watch in watches.items()}
            (root / PACKAGE / "notes.md").touch()
            assert original == {name: signals(watch) for name, watch in watches.items()}
            # Воспроизводим только добавления. Правки старых модулей скрыли бы разницу.
            for name in sorted(added):
                (root / PACKAGE / name).write_bytes(after[name])
            changed = {name: signals(watch) != original[name] for name, watch in watches.items()}
            print(revision[:8], len(before), len(added), changed)
            assert changed == {"file": False, "fileset": True}


def cost():
    files = modules(BASE)
    print("modules", len(files), "bytes", sum(map(len, files.values())))
    with TemporaryDirectory() as work:
        watches = prepare(Path(work), files)
        expected = {name: signals(watch) for name, watch in watches.items()}
        timings = {name: [] for name in watches}
        for i in range(24):
            for name in (watches if i % 2 else reversed(watches)):
                start = perf_counter()
                observed = watches[name].observe()
                timings[name].append((perf_counter() - start) * 1000)
                assert observed == expected[name]
        for name, durations in timings.items():
            print(name, "median ms", round(median(durations), 2), "signal bytes", len(canonical(expected[name]).encode()))


if __name__ == "__main__":
    additions()
    cost()
