"""Независимый запуск V1. Все рабочие файлы создаются в указанном новом каталоге TEMP."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import zipfile


if not __debug__:
    raise RuntimeError("Сверка требует включённых assert: не использовать -O и PYTHONOPTIMIZE.")


FIXTURE = Path(__file__).resolve().parents[2]
BASE = "e8ea2b9a2b2276ae27987d1a04ae6d8b354ff8bb"
PIN = "51a79f554bb40cd197848f30238fdd341ae8abefe74762507244863d3d223b7e"
SALTS = {"open": "open-3122-development", "selection": "selection-f0a91a561b"}


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read(path):
    b = path.read_bytes()
    if path.suffix == ".gz":
        b = gzip.decompress(b)
    value = json.loads(b)
    assert b == encode(value) + b"\n", path
    return value


def save(path, value):
    with path.open("xb") as f:
        f.write(encode(value) + b"\n")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=FIXTURE.parents[1])


def setup(root):
    assert root.parent == Path(tempfile.gettempdir()).resolve()
    root.mkdir()
    source = root / "source"
    archive = FIXTURE / "source.zip"
    meta = read(FIXTURE / "preselection.json")
    assert meta["base"] == BASE and meta["source_sha256"] == sha(archive.read_bytes()) == PIN
    assert meta["prereg"] == sha((FIXTURE / "prereg.json").read_bytes())
    registered = read(FIXTURE / "prereg.json")
    assert registered["python"] == platform.python_version()
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        assert len(set(names)) == len(names)
        for name in names:
            assert name.startswith(("continuum_next/", "experiments/continuum3_v3/"))
            assert (source / name).resolve().is_relative_to(source)
        z.extractall(source)
    files = git("ls-tree", "-r", "--name-only", BASE, "--", "continuum_next").decode().splitlines()
    hashes = {}
    for name in files:
        b = (source / name).read_bytes()
        assert b == git("show", BASE + ":" + name), name
        hashes[Path(name).name] = sha(b)
    assert set(files) == {p.relative_to(source).as_posix() for p in (source / "continuum_next").rglob("*") if p.is_file()}
    versions = registered["versions"]
    assert sha(encode(hashes)) == versions["core_hash"]
    exp = source / "experiments/continuum3_v3"
    scripts = {p.relative_to(exp).as_posix(): sha(p.read_bytes()) for p in exp.rglob("*.py")
               if not p.name.startswith("test_")}
    assert scripts == versions["files"]
    assert sha((exp / "CONTRACT.md").read_bytes()) == versions["contract"]
    assert {k: scripts[k + "/solution.py"] for k in ("p1","p2")} == meta["authors"]
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "venv", "--without-pip", str(root / "venv")], check=True)
    evidence = dict(base=BASE, archive=PIN, objects=len(names), core=len(files), core_hash=versions["core_hash"],
                    scripts=len(scripts), prereg=meta["prereg"], python=platform.python_version(), pip=False)
    save(root / "source.json", evidence)
    print(evidence, flush=True)


def call(root, command, folder, *args, failure=None):
    python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    scratch = root / "scratch"
    scratch.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "COMSPEC")}
    env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
    start = time.monotonic()
    print(command, folder, *args, flush=True)
    run = subprocess.run([str(python), "-B", "-X", "utf8", "-m", "experiments.continuum3_v3",
                          command, str(root / folder), *args], cwd=root / "source", env=env, capture_output=True)
    lines = [json.loads(s) for s in run.stdout.decode().splitlines()]
    err = run.stderr.decode().strip().splitlines()
    row = dict(command=[command, folder, *args], seconds=round(time.monotonic()-start, 3),
               status=run.returncode, result=lines, error=err[-1] if err else None)
    with (root / "log.jsonl").open("ab") as f:
        f.write(encode(row) + b"\n")
    print(row, flush=True)
    if failure:
        assert run.returncode != 0 and failure in row["error"], row
        return
    if run.returncode:
        raise RuntimeError(run.stderr.decode())
    assert not err, err
    return lines[-1]


def inventory(root, split):
    return {p.name: [sha(p.read_bytes()), p.stat().st_mtime_ns] for p in (root / split / "records").iterdir()}


def begin(root, split):
    call(root, "prepare", split, "--split", split, "--salt", SALTS[split])
    call(root, "check", split)
    status = call(root, "run", split, "--stop-after", "3", "--jobs", "2")
    assert status["complete"] == 3 and status["assigned"] == 24 and not status["sealed"]
    call(root, "audit", split, failure="incomplete series")
    save(root / (split + "-head.json"), inventory(root, split))


def finish(root, split):
    expected = read(root / (split + "-head.json"))
    assert expected == inventory(root, split)
    result = call(root, "resume", split, "--jobs", "2")
    completed = inventory(root, split)
    assert expected.items() <= completed.items() and len(completed) == 24
    assert result["verified"] == result["assigned"] == 24 and result["api_calls"] == 0
    assert result == call(root, "audit", split, "--jobs", "2")
    assert completed == inventory(root, split)


if __name__ == "__main__":
    mode, location = sys.argv[1:]
    root = Path(location).resolve()
    if mode == "begin":
        setup(root)
        for split in SALTS:
            begin(root, split)
    elif mode == "finish":
        for split in SALTS:
            finish(root, split)
    else:
        raise ValueError(mode)
