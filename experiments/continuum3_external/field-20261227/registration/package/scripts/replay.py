"""Replay the archived baseline and three supplementary checks using a trusted source tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts"
CHECKS = ROOT / "checks"
BASE = ROOT / "baseline"
REV = "c853099725d0c320210fe4efa4dac33869977eb6"
EXTRA = {"check_transfer.py": "transfer-sensitivity.json",
         "check_wildwood.py": "wildwood-100.json", "check_tide170.py": "tide-170.json"}


def read(p):
    return json.loads(p.read_bytes())


def demand(ok, msg):
    if not ok:
        raise ValueError(msg)


def run(repo, out):
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ required")
    if out == repo or repo in out.parents or out == ROOT or ROOT in out.parents:
        raise ValueError("Choose a new results directory outside the package and repository")
    files = read(CHECKS / "inputs.json")
    with tempfile.TemporaryDirectory(prefix="cn-replay-") as tmp:
        snapshot = Path(tmp).resolve()
        for rel, expected in files.items():
            dest = (snapshot / rel).resolve()
            demand(snapshot in dest.parents, f"Unexpected path {rel}")
            data = (repo / rel).read_bytes()
            if dest.suffix != ".whl":
                data = data.replace(b"\r\n",b"\n")
            demand(hashlib.sha256(data).hexdigest() == expected, f"Expected {REV}, mismatch in {rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        out.mkdir(parents=True, exist_ok=False)
        opts = [sys.executable, "-B", "-S", "-X", "utf8"]
        env = os.environ.copy()
        for k in ("PYTHONOPTIMIZE","PYTHONPATH","PYTHONHOME"):
            env.pop(k, None)
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        print(f"Verified {len(files)} selected files. Replaying local baseline.", flush=True)
        subprocess.run([*opts, BASE/"recheck.py", snapshot, out/"baseline"],
                       cwd=snapshot, check=True, env=env)
        fresh, old = read(out/"baseline/summary.json"), read(BASE/"results/summary.json")
        demand({k:v for k,v in fresh.items() if k != "python"} ==
               {k:v for k,v in old.items() if k != "python"}, "Baseline summary mismatch")
        for topic in old["experiments"]:
            name = topic.replace("/", "-")+".json"
            demand(read(out/"baseline"/name)==read(BASE/"results"/name), f"{topic} mismatch")
        for script, name in EXTRA.items():
            result = subprocess.run([*opts, TOOLS/script, snapshot], cwd=snapshot,
                                    stdout=subprocess.PIPE, env=env)
            (out/name).write_bytes(result.stdout)
            result.check_returncode()
            demand(read(out/name)==read(CHECKS/name), f"Recalculated data differ in {name}")
            print(name, "OK")
        result = dict(revision=REV, input_files=len(files), python=sys.version.split()[0],
                      baseline_summary_matches=True, matched_experiments=list(old["experiments"]),
                      supplemental_checks=list(EXTRA.values()), mcp=False, new_model_sessions=False,
                      new_external_experiments=False)
        (out/"replay.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
        print("OK",out/"replay.json")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    try:
        run(args.repo.resolve(strict=True),args.out.resolve())
    except (OSError,ValueError,subprocess.CalledProcessError) as exc:
        cli.error(str(exc))
