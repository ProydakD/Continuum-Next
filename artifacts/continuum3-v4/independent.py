"""Запуск сохранённых независимых скриптов на автономно восстановленных данных."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import ROOT, extract, read, require, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, required=True, help="directory restored with offline.py")
    parser.add_argument("--out", type=Path, required=True, help="new directory outside checkout")
    parser.add_argument("--role", choices=("V1", "V2", "both"), default="both")
    args = parser.parse_args()
    base, work = args.replay.resolve(), args.out.resolve()
    require(not work.is_relative_to(ROOT.parents[1]) and not work.is_relative_to(base),
            "require separate external directories")
    work.mkdir(parents=True, exist_ok=False)
    for old, new in (("run", "final"), ("vault", "private/final"), ("src", "seal1"), ("token-cache", "token-cache")):
        shutil.copytree(base / old, work / new)
    extract(ROOT / "journey/stages.zip", work / "journey")
    report = work / "journey/journey.json"
    if not report.exists():
        shutil.copyfile(ROOT / "journey/journey.json", report)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTHONHOME", "PYTHONPATH"))}
    env.update(TIKTOKEN_CACHE_DIR=str(work / "token-cache"), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")

    def invoke(script, *arguments):
        run = ("import runpy,sys;from pathlib import Path;sys.argv.pop(0);"
               "sys.path.insert(0,str(Path(sys.argv[0]).resolve().parent));"
               "runpy.run_path(sys.argv[0],run_name='__main__')")
        command = [sys.executable, "-I", "-B", "-X", "utf8", "-c", run, script, *arguments]
        tag = script.stem + ("-" + str(arguments[-1]) if script.stem == "run" else "")
        with (work / (tag + ".stdout")).open("xb") as stdout, (work / (tag + ".stderr")).open("xb") as stderr:
            result = subprocess.run(command, cwd=work, env=env, stdout=stdout, stderr=stderr)
        (work / (tag + ".exit")).write_bytes(f"{result.returncode}\n".encode())
        print(tag, "exit", result.returncode, flush=True)
        require(not result.returncode, tag + ": read .stderr in the output directory")

    if args.role in ("both", "V1"):
        role = ROOT / "roles/V1"
        reviewer = work / "review-v1"
        shutil.copytree(work / "seal1", reviewer / "seal1")
        shutil.copytree(work / "private/final", reviewer / "vault")
        shutil.copytree(work / "final/inputs", reviewer / "final/inputs")
        programs = work / "v1-code"
        programs.mkdir()
        for source in role.glob("*.py"):
            shutil.copyfile(source, programs / source.name)
        for name in ("pins", "rules", "reader", "traces", "adapt", "cross", "chain", "estimate"):
            invoke(programs / (name + ".py"), work, ROOT)
        require(sha(programs / "blind.json") == sha(role / "blind.json"), "V1 recount changed")
        print("V1:", sha(programs / "blind.json"), flush=True)
    if args.role in ("both", "V2"):
        role = ROOT / "roles/V2"
        reviewer = work / "review-v2"
        shutil.copytree(work / "seal1", reviewer / "seal1")
        for topic in ("I", "II", "III", "IV", "V"):
            invoke(role / "run.py", reviewer, topic)
        for name in ("reissue", "extras", "collect"):
            invoke(role / (name + ".py"), reviewer)
        observed = read(reviewer / "results.json")
        reference = read(role / "results.json")
        for part in ("stages", "reissue", "checks", "inputs", "scripts"):
            require(observed[part] == reference[part], "V2 " + part + " changed")
        print("V2:", sha(reviewer / "results.json"), "same tested fields", flush=True)


if __name__ == "__main__":
    main()
