"""Check an unpacked kit, run QA, optionally recheck the external repository."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent


def require(cond, label):
    if not cond:
        raise ValueError(label)


def integrity():
    rows=[]
    for path in sorted(ROOT.rglob("*"),key=lambda x:x.relative_to(ROOT).as_posix()):
        require(not path.is_symlink(),"unexpected link")
        if path.is_file() and path!=ROOT/"SHA256SUMS":
            rows.append(hashlib.sha256(path.read_bytes()).hexdigest()+"  "+path.relative_to(ROOT).as_posix())
    require(rows==(ROOT/"SHA256SUMS").read_text(encoding="utf-8").splitlines(),"file set or hash mismatch")
    print("PASS files",len(rows),flush=True)


def call(*args,python=sys.executable,site=False):
    cmd=[str(python),"-B","-X","utf8"]+([] if site else ["-S"])+list(map(str,args))
    proc=subprocess.run(cmd,cwd=ROOT,capture_output=True)
    if proc.returncode:
        print((proc.stdout+proc.stderr).decode("utf-8","replace")[-1800:])
        raise RuntimeError("failed: "+str(args[0]))
    return proc.stdout


def reference(name):
    return json.loads((ROOT/"results"/(name+".json")).read_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path)
    parser.add_argument("--memory-python",type=Path,help="interpreter with MemPalace in a separate environment")
    args=parser.parse_args()
    require(sys.version_info >= (3,12),"use Python 3.12+")
    integrity()
    call("-m","unittest","discover","-s","tests")
    print("PASS unit tests")
    require(json.loads(call("scripts/scenarios.py"))==reference("scenarios"),"known-answer failure")
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)/"demo"
        call("scripts/simulate.py",root,"--mode","recent")
        (root/"plan.jsonl").rename(root/"expected.jsonl")
        call("scripts/study.py",root)
        require((root/"plan.jsonl").read_bytes()==(root/"expected.jsonl").read_bytes(),"schedule mismatch")
        result=json.loads(call("scripts/analyze.py",root))
        require(result["stage"]=="synthetic" and result["assignments"]==3240 and
                result["history_growth_200_minus_50_pp"]["mean"]==0,"integration")
    print("PASS synthetic contrasts, schedule and CLI")
    require(not args.memory_python or args.repo,"--memory-python requires --repo")
    if args.repo:
        repo=args.repo.resolve()
        require(json.loads(call("scripts/baseline.py","--repo",repo))==reference("baseline"),"history")
        call("previous-review/recount.py","--check",repo)
        print("PASS archived baseline and previous review")
        if args.memory_python:
            r=call("scripts/memory_probe.py","--repo",repo,python=args.memory_python.absolute(),site=True)
            require(json.loads(r)==reference("memory_probe"),"memory preflight")
            print("PASS persistence probe (lexical only for C)")
    if not args.repo:
        print("SKIP external repository checks (supply --repo)")
    if not args.memory_python:
        print("SKIP memory probe (supply --repo and --memory-python)")
    integrity()
    print("PASS kit verification. No longitudinal field results.")


if __name__=="__main__":
    main()
