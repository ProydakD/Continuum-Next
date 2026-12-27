"""Record the exit code of a documented public lab CLI (never its environment)."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

from .files import ROOT, dump, sha, utc, write


def run(tag, command):
    folder = ROOT / "raw/commands"
    if not re.fullmatch(r"[a-z0-9-]+", tag):
        raise ValueError("use a new safe log name")
    log = folder / f"{tag}.json"
    start = folder / f"{tag}.start"
    if start.exists() or log.exists():
        raise FileExistsError("preserve first run; choose a fresh tag")
    safe_args = []
    actual = []
    for arg in command:
        if arg.startswith("sk-") or re.search("authorization|bearer|password|api_key", arg, re.I):
            raise ValueError("no inline credentials")
        safe_args.append(arg)
        actual.append(arg.replace("@repo", str(ROOT.parents[2])))
    begun = utc()
    dump(start, dict(utc=begun, argv=safe_args))
    job = subprocess.run([sys.executable, "-B", "-X", "utf8", *actual],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT)
    output = job.stdout.decode("utf-8", "replace")
    # Keep errors local to this run; normalize paths in the copied transcript.
    for path, replacement in [(str(ROOT), "<LAB>"), (str(ROOT.parents[2]), "<REPO>"),
                              (str(Path.home()), "<HOME>")]:
        output = output.replace(path, replacement).replace(path.replace("\\", "/"), replacement)
    output = output.replace("\r\n", "\n")
    output = re.sub(r"sk-[\w-]{15,}", "<redacted>", output)
    write(folder / f"{tag}.log", output)
    dump(log, dict(start_utc=begun, end_utc=utc(), python=sys.version.split()[0], argv=safe_args,
                   exit_code=job.returncode, log_sha256=sha(output)))
    print(output, end="")
    return job.returncode


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("tag")
    cli.add_argument("command", nargs=argparse.REMAINDER)
    args = cli.parse_args()
    raise SystemExit(run(args.tag, args.command))
