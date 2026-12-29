"""Verify the frozen traces and write the flat public checksum inventory once."""
from p05_scope import HERE, SECRET, demand, locked, put, read, sha, verified
from registration import CATALOG, resolve
from selection import MASK, compute


def finish():
    registry = read(CATALOG)
    entries = locked()
    verified(SECRET / "design.py", registry["authoring"])
    for spec in registry["sample"]:
        resolve(spec, entries[spec["step"]-1])
    mask, _, _, _ = compute()
    demand(read(MASK) == mask, "unverified mask")
    demand((HERE / "README.md").is_file(), "missing field report")
    files = sorted(p for p in HERE.rglob("*") if p.is_file() and p != HERE / "SHA256SUMS")
    demand(all(p.parent == HERE and not p.is_symlink() for p in files), "unexpected path")
    checksum = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in files).encode()
    put(HERE / "SHA256SUMS", checksum)
    print(len(files), sha(checksum))


if __name__ == "__main__":
    finish()
