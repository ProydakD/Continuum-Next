"""Проверка распакованного опыта: стандартная библиотека, без сети, моделей и ключей."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
LIST = ROOT / "SHA256SUMS"


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def inventory():
    names = {}
    for p in ROOT.rglob("*"):
        key = p.relative_to(ROOT).as_posix()
        if p.is_symlink() or (hasattr(p,"is_junction") and p.is_junction()):
            raise ValueError(f"Redirected file: {key}")
        if p.is_dir():
            continue
        if not p.is_file() or any(v.startswith(".env") or v in (".git","__pycache__") for v in p.relative_to(ROOT).parts):
            raise ValueError(f"Unexpected material: {key}")
        if p.suffix.lower() in {".sqlite",".sqlite3",".db",".pyc",".pyo",".pem",".key"}:
            raise ValueError(f"Unexpected material: {key}")
        if p != LIST:
            names[key]=digest(p)
    if len({s.casefold() for s in names})!=len(names):
        raise ValueError("Duplicate case-insensitive paths")
    return names


def manifest(entries):
    return "".join(f"{entries[k]}  {k}\n" for k in sorted(entries)).encode()


def check_files():
    actual = inventory()
    expected = LIST.read_bytes()
    if expected!=manifest(actual):
        known = set(expected.decode().splitlines())
        bad = [name for name,value in actual.items() if f"{value}  {name}" not in known]
        missing = [line[66:] for line in known if line[66:] not in actual]
        raise ValueError(f"Manifest mismatch; new/altered: {bad[:5]}, missing: {sorted(missing)[:5]}")
    return len(actual)


def call(*args, isolated=False):
    flags = ["-B","-S","-X","utf8"]
    if isolated:
        flags.insert(0,"-I")
    env = {k:v for k,v in os.environ.items()
           if k not in {"PYTHONPATH","PYTHONHOME","OPENAI_API_KEY","PYTHONOPTIMIZE","PYTHONHASHSEED"}}
    run = subprocess.run([sys.executable,*flags,*args],cwd=ROOT,capture_output=True,env=env)
    output = run.stdout.decode("utf-8","replace")
    errors = run.stderr.decode("utf-8","replace")
    if run.returncode:
        print(output,errors,file=sys.stderr)
        raise RuntimeError(f"{args} returned {run.returncode}")
    title = " ".join(args)
    detail = [s for s in errors.splitlines() if s.startswith(("Ran ","OK","FAILED"))]
    lines = [*detail,*output.splitlines()[-2:]]
    if args[0].endswith("paired.py"):
        summary = json.loads(output)
        lines = [f"pairs={summary['pairs']}, families={summary['families']}, macro={summary['macro']:.10g}"]
    elif args[0].endswith("independent/check.py"):
        summary = json.loads(output)
        lines = [f"{sum(summary['comparisons'].values())} comparisons, {len(summary['differences'])} differences"]
    elif args[0]=="-m" and args[1]=="audit.check_records":
        lines = output.splitlines()
    print(f"OK {title}: {'; '.join(lines)[:460]}",flush=True)
    return output


def verify():
    print(sys.platform,"Python",sys.version.split()[0],flush=True)
    if not __debug__:
        raise RuntimeError("Run without -O")
    count = check_files()
    print("SHA256SUMS:",count,"files, exact membership",flush=True)
    call("registration/package/scripts/verify.py")
    call("-m","audit.check_records")
    call("-m","src.oracle.release","verify")
    call("audit/reference/review.py")
    call("-m","audit.adjudicate","verify")
    call("-m","src.testsuite")
    call("-m","src.replay")
    decisions = json.loads((ROOT/"DECISIONS.json").read_bytes())["tracks"]
    for arm, name, plan in [("A","transfer/observed-frequency_then_number","transfer"),
                            ("B","heldout_b/full-observed","B-heldout-full"),
                            ("C","metered/observed-target","metered")]:
        result = call("registration/package/scripts/paired.py",arm,
                      f"registration/{plan}-pairs.jsonl",f"derived/{name}.jsonl")
        if json.loads(result)!=decisions[arm]["observed"]:
            raise ValueError(f"Pair mismatch: {arm}")
    call("-m","audit.describe")
    call("audit/countercases/replay.py")
    isolated = json.loads(call("audit/independent/check.py",isolated=True))
    saved = json.loads((ROOT/"audit/independent/comparison.json").read_bytes())
    if isolated!=saved or isolated["differences"] or sum(isolated["comparisons"].values())!=3764:
        raise ValueError("Independent audit mismatch")
    call("-m","audit.technical")
    if count!=check_files():
        raise ValueError("Changes during verification")
    print("PASS: 99 tables; independent audit 3764/3764; decisions",
          ", ".join(f"{k}={v['decision']}" for k,v in decisions.items()),
          "; all original files intact")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--hash-only",action="store_true",help="Только точный состав и SHA-256")
    if cli.parse_args().hash_only:
        print("SHA256SUMS:",check_files(),"files")
    else:
        verify()
