"""Verify the checksums, source snapshot, wheel modules and recorded acceptance.
Usage: python -I -B verify.py PATH_TO_RELEASE
"""
import base64
import csv
from email.parser import BytesParser
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import tomllib
from zipfile import ZipFile


def check(ok, where):
    if not ok:
        raise ValueError(f"mismatch: {where}")


def digest(blob):
    return sha256(blob).hexdigest()


def manifest(blob, names, read):
    listed = set()
    for line in blob.decode().splitlines():
        expected, name = line.split("  ", 1)
        check(name in names and name not in listed, name)
        check(digest(read(name)) == expected, name)
        listed.add(name)
    check(listed == set(names) - {"SHA256SUMS"}, "file list")


def acceptance(archive, reader):
    for source in ("source-py313", "wheel-py311", "linux/fixed"):
        data = json.loads(archive.read(f"runs/{source}/summary.json"))
        check(data["client"] == reader and data["mode"] == "fixed", source)
        check(data["all_six"] and data["expected_outcome"], source)
        check(set(data["results"]) == {f"F{i}" for i in range(1, 7)}, source)
        for group, row in data["results"].items():
            check(row["fixed"] and row["status"] == "passed", group)
            check(row["sha256"] == digest(archive.read("kit/checks/" + row["script"])), group)
    counts = set()
    for source in ("unit-py311", "unit-py313", "linux/unit"):
        log = archive.read(f"runs/{source}.log").decode("utf-8")
        check(re.search(r"^OK \(skipped=\d+\)", log, re.M), source)
        counts.add(int(re.search(r"^Ran (\d+) tests", log, re.M)[1]))
    check(len(counts) == 1, "test count")
    for run in ("unit-py311", "unit-py313", "source-py313", "wheel-py311", "interop-interop",
                "control", "pilots-py313", "build", "regress-" + reader):
        check(json.loads(archive.read(f"runs/{run}.log.json"))["returncode"] == 0, run)
    pilots = json.loads(archive.read("runs/pilots/results.json"))
    check(len(pilots) == 9 and not any(pilots.values()), "pilots")
    linux = json.loads(archive.read("runs/linux/results.json"))
    check(all(row["code"] == 0 for row in linux), "Linux exit codes")
    return counts.pop()


folder = Path(sys.argv[1]).resolve()
files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
manifest((folder / "SHA256SUMS").read_bytes(), files, lambda name: (folder / name).read_bytes())
with ZipFile(folder / "verification.zip") as reports:
    check(reports.testzip() is None, "verification.zip")
    names = reports.namelist()
    check(len(set(names)) == len(names), "reports")
    manifest(reports.read("SHA256SUMS"), names, reports.read)
    info = json.loads(reports.read("release/build.json"))
    rebuilt = json.loads(reports.read("rebuild/build.json"))
    for field in ("version", "source", "wheel_sha256", "patch_sha256", "source_sha256"):
        check(info[field] == rebuilt[field], "rebuild " + field)
    wheel = folder / "wheel" / info["wheel"]
    check(digest(wheel.read_bytes()) == info["wheel_sha256"], "wheel")
    source = reports.read("release/source.zip")
    check(digest(source) == info["source_sha256"], "source")
    check(digest(reports.read("release/source.patch")) == info["patch_sha256"], "patch")
    with ZipFile(io.BytesIO(source)) as code:
        check(code.comment.decode() == info["source"], "Git revision")
        check(tomllib.loads(code.read("pyproject.toml").decode())["project"]["version"] == info["version"],
              "metadata")
        modules = {path: digest(code.read(path)) for path in code.namelist()
                   if path.startswith("continuum_next/") and path.endswith(".py")}
    check(modules == info["source_modules"], "sources")
    with ZipFile(wheel) as package:
        entries = package.namelist()
        record, = (n for n in entries if n.endswith(".dist-info/RECORD"))
        meta, = (n for n in entries if n.endswith(".dist-info/METADATA"))
        check(BytesParser().parsebytes(package.read(meta))["Version"] == info["version"], "METADATA")
        rows = list(csv.reader(io.StringIO(package.read(record).decode())))
        check(sorted(row[0] for row in rows) == sorted(entries), "RECORD file list")
        check(len(entries) == len(set(entries)) == info["record"], "wheel entries")
        for name, fingerprint, size in rows:
            if name == record:
                check(not fingerprint and not size, name)
                continue
            content = package.read(name)
            actual = base64.urlsafe_b64encode(sha256(content).digest()).decode().rstrip("=")
            check(str(len(content)) == size and fingerprint == "sha256=" + actual, name)
        check(modules == {p: digest(package.read(p)) for p in entries
                          if p.startswith("continuum_next/") and p.endswith(".py")}, "installed modules")
    number = acceptance(reports, info["version"])
    print(f"{info['version']}  {info['source']}  {info['wheel_sha256']}")
    print(f"{len(modules)} modules, {len(rows)} RECORD entries, {len(names)} verification files")
    print(f"{number} tests discovered in each run, 3 complete F1–F6 reports, 9 pilots")
