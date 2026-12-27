"""Read-only inventory; no Git writes, secrets, profiles or ignored/private data."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

BASE = "c853099725d0c320210fe4efa4dac33869977eb6"
GROUPS = {
    "product": ["continuum_next", "pyproject.toml", "CHANGELOG.md", "README.md", "continuum.watch.json"],
    "prior_research": ["experiments", "artifacts", "stock_audit"],
    "tests": ["tests", "tests_transfer6", "tests_transfer7"],
    "transfer6": ["artifacts/continuum3-v6", "experiments/continuum3_v6", "tests_transfer6"]
}


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args])


def fingerprint(paths):
    digest = hashlib.sha256()
    count = size = 0
    for name in sorted(paths):
        path = Path(name)
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or redirected file: {name}")
        blob = path.read_bytes()
        digest.update(name.encode("utf-8") + b"\0" + hashlib.sha256(blob).digest())
        count += 1
        size += len(blob)
    return dict(count=count, bytes=size, sha256=digest.hexdigest())


def inventory():
    root = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    if Path.cwd().resolve() != root:
        raise ValueError("Run from source repo root")
    head = git("rev-parse", "HEAD").decode().strip()
    if head != BASE:
        raise ValueError(head)
    tracked = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                  *sum(GROUPS.values(), []), ":(exclude)experiments/continuum3_external/").decode()
    files = set(tracked.strip("\0").split("\0"))
    snapshots = {group: fingerprint(p for p in files if any(p == prefix or p.startswith(prefix + "/")
                                                          for prefix in prefixes))
                 for group, prefixes in GROUPS.items()}
    snapshots["packet"] = fingerprint(p.as_posix() for p in Path(".work/CN274-T8").rglob("*") if p.is_file())
    status = git("status", "--porcelain", "--branch", "--", ".", ":(exclude)experiments/continuum3_external/").decode()
    return dict(head=head, branch=git("branch", "--show-current").decode().strip(),
                status=status.splitlines(), product_and_history=snapshots)


if __name__ == "__main__":
    target = Path(sys.argv[1])
    state = inventory()
    with target.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(state, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print(state["product_and_history"])
    if len(sys.argv) > 2:
        if state != json.loads(Path(sys.argv[2]).read_bytes()):
            sys.exit("Inventory changed")
        print("Unchanged")
