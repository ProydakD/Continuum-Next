"""Побайтовая проверка принятой локальной поставки. С --repeat нужна папка вне Git."""
from pathlib import Path
import argparse
from hashlib import sha256
import json
import subprocess
import sys
import zipfile


HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / name).read_bytes())


def require(test, name):
    if not test:
        raise ValueError(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=Path)
    parser.add_argument("--kit", type=Path, default=HERE.parents[1] / ".work/CN273-T6")
    parser.add_argument("--archive", type=Path, default=HERE.parents[1] / "baseline-2.7.2.zip")
    parser.add_argument("--bash", default="bash")
    args = parser.parse_args()
    files = set()
    for line in (HERE / "SHA256SUMS").read_text("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        path = (HERE / name).resolve()
        require(path.is_relative_to(HERE) and name not in files, name)
        require(sha256(path.read_bytes()).hexdigest() == digest, name)
        files.add(name)
    actual = {f.relative_to(HERE).as_posix() for f in HERE.rglob("*")
              if f.is_file() and "__pycache__" not in f.parts and f != HERE / "SHA256SUMS"}
    require(actual == files, str(actual ^ files))
    manifest = read("BASE.json")
    for name, pair in manifest["files"].items():
        require(sha256((HERE / "modified" / name).read_bytes()).hexdigest() == pair["new"], name)
    require(manifest["candidate_patch"] == sha256((HERE / "source.patch").read_bytes()).hexdigest(), "patch")
    wheel, = (HERE / "accepted/wheel").glob("*.whl")
    tx = read("transaction/verified.json")
    require(tx["statuses"] == [1, 0, 1, 0], "rollback")
    require(sha256(wheel.read_bytes()).hexdigest() == tx["rebuilt"], "rebuild")
    acc = read("roles/release_qa/candidate/accept-after.stdout")
    require(read("roles/release_qa/VERDICT.json")["verdict"] == "ACCEPT", "independent QA")
    require(acc["ok"] and acc["wheel"]["sha256"] == tx["rebuilt"], "accept")
    for target in ("source", "wheel_tree"):
        require(acc[target]["mapping"] == dict(checks=216, failures=0, choice_changes=0), target)
        require(acc[target]["mirror"] == dict(checks=72, passed=72, foreign_miss_votes=0), target)
    require(not any(read("p3_delta.stdout")["changes"].values()), "P3")
    with zipfile.ZipFile(wheel) as z:
        require(z.testzip() is None and not any("experiments/" in n for n in z.namelist()), "wheel")
        src = "continuum_next/planning_history.py"
        require(z.read(src) == (HERE / "modified" / src).read_bytes(), "changed module")
    print(json.dumps(dict(files=len(files), wheel=tx["rebuilt"], rollback=tx["statuses"])), flush=True)
    if args.repeat:
        work = args.repeat.resolve()
        work.mkdir(parents=True)
        py = [sys.executable, "-B", "-X", "utf8"]
        subprocess.run([*py, HERE / "transaction.py", "--archive", args.archive, "--kit", args.kit,
                        "--wheel", wheel, "--work", work / "transaction", "--out", work / "logs",
                        "--bash", args.bash], check=True)
        subprocess.run([*py, HERE / "check.py", "after", "--repo", work / "transaction/copy",
                        "--kit", args.kit, "--wheel", wheel, "--out", work / "after"], check=True)


if __name__ == "__main__":
    main()
