"""Rebuild both trees in fresh space. Read-only with respect to the current checkout."""
import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

CURRENT = Path(__file__).resolve().parent
PREVIOUS = CURRENT.parent / "cn-261"
ROOT = CURRENT.parents[1]
BASE = "49c286b59b4a3f83e5d5ecf0a1175af0bd4e6d7d"


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify(path, folder, tag):
    snapshot = json.loads((folder / f"{tag}.snapshot.json").read_bytes())
    actual = {name.relative_to(path).as_posix(): checksum(name) for name in path.rglob("*") if name.is_file()}
    expected = snapshot["files"]
    if expected != actual:
        bad = sorted(k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k))
        raise ValueError(f"{tag}: {len(bad)} differing files, e.g. {bad[:3]}")
    value = sha256(json.dumps(actual, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert snapshot["sha256"] == value and snapshot["head"] == BASE
    print(tag, len(actual), value, flush=True)


def git(where, *cmd):
    print("git", *cmd, flush=True)
    subprocess.run(["git", "-c", "core.autocrlf=false", *cmd], cwd=where, check=True)


def reconstruct(target, check_checkout):
    base = target / "base260"
    base.mkdir()
    zipped = target / "base260.zip"
    git(ROOT, "archive", "--format=zip", "-o", zipped, BASE)
    with ZipFile(zipped) as archive:
        archive.extractall(base)
    verify(base, PREVIOUS, "base260")
    verify(base, PREVIOUS, "start")
    previous = base
    for folder, tag in [(PREVIOUS, "fix261"), (CURRENT, "candidate270")]:
        patch = folder / "source.patch"
        assert checksum(patch) == json.loads((folder / "VERIFICATION.txt").read_bytes())["inputs"]["source.patch"]
        dest = target / tag
        shutil.copytree(previous, dest)
        git(dest, "apply", "--check", patch)
        git(dest, "apply", patch)
        verify(dest, folder, tag)
        previous = dest
    if check_checkout:
        monitored = {"README.md", "CHANGELOG.md", "pyproject.toml", "continuum_next", "docs",
                     "tests", "experiments", "examples"}
        expected = json.loads((CURRENT / "candidate270.snapshot.json").read_bytes())["files"]
        relevant = {name: h for name, h in expected.items() if name.split("/")[0] in monitored}
        assert relevant
        for name, digest in relevant.items():
            assert checksum(ROOT / name) == digest, name
        print("checkout: all", len(relevant), "listed product, experiment, doc and test files identical")


def main():
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="new directory outside the repository; keep all three trees")
    parser.add_argument("--check-checkout", action="store_true", help="compare listed workspace deliverables, too")
    args = parser.parse_args()
    if args.export:
        target = args.export.resolve()
        if target.is_relative_to(ROOT):
            sys.exit("Use an external directory")
        target.mkdir(parents=True, exist_ok=False)
        reconstruct(target, args.check_checkout)
    else:
        with tempfile.TemporaryDirectory(prefix="cn-rebuild-") as work:
            reconstruct(Path(work), args.check_checkout)


if __name__ == "__main__":
    main()
