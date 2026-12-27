"""Развернуть пломбу в НОВЫЙ каталог и, по отдельному запросу, исполнить B / машинную C."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from src.files import ROOT, dump, read, ref, sha, utc, write
from src.freeze import ANCHORS, FINAL, KEYS, REFERENCE_OUTPUT, check, jobs, validate
from src.state import BASE

LOCKFILE = Path("technical/start.json")


def safe_copy(target):
    dest = target.resolve()
    if dest.is_relative_to(ROOT) or ROOT.is_relative_to(dest):
        raise ValueError("Use a new directory outside the delivery")
    return dest


def init(target):
    dest = safe_copy(target)
    seal = check()
    dest.mkdir(parents=True, exist_ok=False)
    with ZipFile(ANCHORS/"before-run.zip") as archive:
        for name in archive.namelist():
            location = (dest/name).resolve()
            if not location.is_relative_to(dest) or location.relative_to(dest).as_posix() != name:
                raise ValueError("Malformed archived name")
            write(location, archive.read(name))
    for p in (ANCHORS/"before-run.zip", ANCHORS/"archive.sha256"):
        write(dest/ref(p), p.read_bytes())
    session_ids = [j["session_id"] for stage in FINAL for j in jobs(stage)]
    if len(set(session_ids)) != 147 or any(
        (dest/"raw/readers"/i/"1.json").exists() for i in session_ids
    ):
        raise ValueError("Unexpected reader state")
    verify_empty(dest)
    print("New pre-run copy:", seal, "147 pending sessions. No API calls.")


def verify_empty(dest):
    names = validate(ANCHORS/"before-run.sha256")
    for relative, expected in names.items():
        if sha(dest/relative) != expected:
            raise ValueError("Source changed: " + relative)
    if any((dest/f).exists() for f in KEYS | REFERENCE_OUTPUT |
           {"raw/heldout_b", "raw/heldout_c", "DECISIONS.json", str(LOCKFILE)}):
        raise ValueError("Require a fresh registered copy without outcomes or keys")


def measure(target, repo):
    """Только локальные команды; снапшоты уже должны быть восстановлены в кэше."""
    dest = safe_copy(target)
    verify_empty(dest)
    head = subprocess.check_output(["git","-C",str(repo),"rev-parse","HEAD"],text=True).strip()
    if head != BASE or not (repo/"continuum_next/store.py").is_file():
        raise ValueError("Wrong baseline")
    expected = read(ROOT/"raw/environment/before.json")["product_and_history"]["product"]
    from src.state import GROUPS, fingerprint
    old = Path.cwd()
    try:
        os.chdir(repo)
        listing = subprocess.check_output(["git","ls-files","-z","--cached","--others",
                                           "--exclude-standard","--",*GROUPS["product"]])
        actual = fingerprint(set(listing.decode().strip("\0").split("\0")))
    finally:
        os.chdir(old)
    if actual != expected:
        raise ValueError("The product bytes differ. Use the same checkout including line endings.")
    dump(dest/LOCKFILE, dict(started=utc(), registration=sha(ANCHORS/"before-run.zip"),
         git=head, report=sha(ROOT/"DECISIONS.json"), supplement=sha(ROOT/"audit/technical-protocol.md"),
         driver=sha(Path(__file__)), product=actual, keys_present=False, paid=False))
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(repo),env.get("PYTHONPATH","")])
    env.pop("OPENAI_API_KEY",None)
    for branch in ("b","c"):
        args = ["-B","-X","utf8","-m","src.arm_" + branch,"run","--split","heldout"]
        if branch == "b":
            args.extend(["--repo", str(repo)])
        start = utc()
        process = subprocess.run([sys.executable,*args], cwd=dest, env=env, capture_output=True)
        end = utc()
        output = (process.stdout+process.stderr).decode("utf-8","replace")
        for path, replacement in ((repo,"<REPO>"), (dest,"<RUN>"), (Path.home(),"<HOME>")):
            output = output.replace(str(path),replacement)
        dump(dest/f"technical/{branch}.json",
             dict(start=start,finish=end,argv=[x if x!=str(repo) else "<REPO>" for x in args],
                  exit_code=process.returncode,output=output))
        print(branch,process.returncode,output,flush=True)
        process.check_returncode()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("op", choices=["init","machines"])
    cli.add_argument("dest", type=Path)
    cli.add_argument("--repo", type=Path)
    opts = cli.parse_args()
    if opts.op == "init":
        init(opts.dest)
    elif opts.repo is not None:
        measure(opts.dest,opts.repo.resolve())
    else:
        cli.error("Supply --repo pointing at the baseline")
