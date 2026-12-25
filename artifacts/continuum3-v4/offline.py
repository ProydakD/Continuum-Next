"""Автономное восстановление только проверенных локальных файлов. Сети и ключей нет."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
RC = ROOT.parent / "cn-271" / "accepted"
BUNDLE = "CN271-T4-results/4034ab883bf86f38"
WHEEL = "continuum_next-2.7.1-py3-none-any.whl"


def read(path):
    return json.loads(path.read_bytes())


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verified(path, value):
    require(sha(path) == value, "SHA-256 mismatch: " + path.name)
    return path


def extract(path, folder):
    with ZipFile(path) as archive:
        for info in archive.infolist():
            dst = folder / info.filename
            require(dst.resolve().is_relative_to(folder.resolve()) and not info.is_dir()
                    and not stat.S_ISLNK(info.external_attr >> 16), "unexpected archive path")
            dst.parent.mkdir(exist_ok=True, parents=True)
            with archive.open(info) as src, dst.open("xb") as target:
                shutil.copyfileobj(src, target, 1024 * 1024)


def resolve(record, archive_dir):
    symbol = "%LOCALAPPDATA%/" + BUNDLE + "/"
    name = record["name"]
    base, rel = (archive_dir, name[len(symbol):]) if name.startswith(symbol) else (ROOT.parents[1], name)
    target = base / rel
    require(target.resolve().is_relative_to(base.resolve()), "unexpected path")
    return verified(target, record["sha256"])


def restore_local(where, archive_dir):
    where.mkdir(parents=True, exist_ok=False)
    frozen = read(ROOT / "freeze.json")
    lock = read(ROOT / "input-freeze.json")
    verified(ROOT / "freeze.json", lock["freeze"])
    core = read(verified(ROOT / "core.json", frozen["core"]))
    extract(verified(RC / "wheel" / WHEEL, core["wheel"]), where / "src")
    extract(verified(ROOT / "delivery/source.zip", frozen["source"]), where / "src")
    (where / "src/experiments/__init__.py").touch(exist_ok=False)
    inputs = read(ROOT / "data/inputs.json")
    for record, dst in ((inputs["final_judge"], "vault"), (inputs["public_inputs"], "run"),
                        (inputs["tokenizer_offline"], "."), (inputs["pilot_requests"], "run/pilot"),
                        (inputs["local_controls"], "run/pilot")):
        extract(resolve(record, archive_dir), where / dst)
    records = read(ROOT / "data/local-primary.json")
    require(set(records) == {"I", "III", "IV", "V"}, "missing direction")
    for record in records.values():
        extract(resolve(record, archive_dir), where / "run")
    for name, dst, checksum in (
        ("prereg.json", "run", frozen["prereg_file"]),
        ("assignments.json", "run", lock["assignments_sha256"]),
        ("plan.json", "run/pilot", lock["plan_file"]),
    ):
        shutil.copyfile(verified(ROOT / name, checksum), where / dst / name)
    require(sha(where / "vault/seed.json") == lock["seed_commitment"], "private input changed")
    print("Local records restored in a fresh directory", flush=True)


def restore_queue(where, archive_dir):
    target = where / "run/pilot"
    require(not (target / "queue.sqlite3").exists(), "no queue replacement")
    record = read(ROOT / "data/receipts.json")
    extract(resolve(record, archive_dir), target)
    require((target / "queue.sqlite3").is_file(), "missing queue")
    print("Receipts restored; no new model requests", flush=True)


def replay(where, jobs):
    # Позволяем только чтение данных и пересчёт. PYTHONPATH и секреты API не нужны.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTHONPATH", "PYTHONHOME"))}
    env.update(TIKTOKEN_CACHE_DIR=str(where / "token-cache"), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for target, options in [
        ("verify", []),
        ("recount", ["--out", where / "audit"]),
        ("report", ["--audit", where / "audit", "--out", where / "tables"]),
    ]:
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v4",
                                 target, "--root", where / "run", "--vault", where / "vault",
                                 "--jobs", str(jobs), *options], cwd=where / "src", env=env)
        require(result.returncode == 0, f"{target} exit {result.returncode}")
    for source, dest in (("audit", "audit"), ("tables", "tables")):
        official = ROOT / source
        if official.exists():
            for path in official.rglob("*"):
                if path.is_file():
                    verified(where / dest / path.relative_to(official), sha(path))
    manifest = ROOT / "reproduction.json"
    if manifest.is_file():
        for area, files in read(manifest)["identical"].items():
            for name, signature in files.items():
                target = where / area / name
                require(target.resolve().is_relative_to(where), "recount inventory")
                verified(target, signature)
    print("Recomputed all five directions from primary evidence; no API", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new directory outside checkout")
    parser.add_argument("--archives", type=Path, default=Path(os.environ.get("LOCALAPPDATA", ".")) / BUNDLE)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--stage", choices=("all", "local", "receipts", "recount"), default="all")
    args = parser.parse_args()
    root = args.out.resolve()
    require(not root.is_relative_to(ROOT.parents[1]), "keep judge inputs outside checkout")
    require(1 <= args.jobs <= 12, "invalid jobs")
    if args.stage in ("all", "local"):
        restore_local(root, args.archives)
    if args.stage in ("all", "receipts"):
        restore_queue(root, args.archives)
    if args.stage in ("all", "recount"):
        replay(root, args.jobs)


if __name__ == "__main__":
    main()
