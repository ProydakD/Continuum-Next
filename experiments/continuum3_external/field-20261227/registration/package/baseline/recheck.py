"""Run from outside a trusted Continuum-Next checkout. Uses no external models."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REVISION = "c853099725d0c320210fe4efa4dac33869977eb6"
MODULES = """270_interfaces 270_planning 271_direct 271_history 271_identity
272_history 272_interfaces 273_history 273_pairs 274_cursor applicability
cn_delivery context impact planning recall_modes store task_diff""".split()
CYCLES = "wildwood/023 mirage/097 tide/121 tide/122 tide/123 tide/124 tide/164".split()
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo", type=Path)
parser.add_argument("out", type=Path, help="new directory for the results")
args = parser.parse_args()
root, out = args.repo.resolve(), args.out.resolve()
if sys.version_info < (3, 11) or not (root/"continuum_next").is_dir():
    parser.error("Use Python 3.11+ and pass a Continuum-Next root")
out.mkdir(parents=True, exist_ok=False)
env = dict(os.environ, PYTHONPATH=str(root), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
env.pop("PYTHONOPTIMIZE", None)
report = dict(expected_revision=REVISION, python=sys.version.split()[0], mcp=False, indexes={}, tests={}, paging={}, experiments={})

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def save(name, value):
    (out/name).write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")

def run(name, *argv):
    print(name, flush=True)
    job = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", *argv], cwd=root,
                         env=env, encoding="utf-8", capture_output=True)
    if job.stderr:
        (out/(name+".log")).write_text(job.stderr, encoding="utf-8")
    if job.stdout:
        (out/(name+".json")).write_text(job.stdout, encoding="utf-8")
    require(job.returncode == 0, name+" failed, inspect the output directory")
    return job

wheel = next((root/"artifacts/cn-274/wheel").glob("continuum_next-2.7.4-*.whl"))
sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
require(sha == "1c70779c4a407ac9d7da1a53225ca011ec4c8ab9c5e088036568864c42099ac5", "Unexpected wheel")
with zipfile.ZipFile(wheel) as z:
    names = {p for p in z.namelist() if p.endswith(".py")}
    require(names == {p.relative_to(root).as_posix() for p in (root/"continuum_next").rglob("*.py")}, "Module list differs")
    changed = [p for p in names if z.read(p) != (root/p).read_bytes()]
    require(all(z.read(p).replace(b"\r\n", b"\n") == (root/p).read_bytes().replace(b"\r\n", b"\n") for p in changed), "Code differs")
    report["wheel"] = dict(sha256=sha, modules=len(names), line_endings_only=sorted(changed))
for lab, n in [("wildwood",100), ("mirage",100), ("tide",200)]:
    counts = Counter()
    for line in (root/"experiments"/lab/"INDEX.md").read_text(encoding="utf-8").splitlines():
        m = re.search(r"\[([^\]]+)\]\((\d{3})/REPORT.md\)",line)
        if m:
            label, key = m.groups()
            require(int(key) == counts.total()+1 and all(f"({key}/{f})" in line for f in ("PLAN.md","result.json")), lab+" "+key)
            counts[label] += 1
    require(counts.total()==n, "Index size differs")
    report["indexes"][lab] = counts
for name, arguments, expected, skips in [
    ("selected", ["-c", "import sys,unittest;sys.path.insert(0,'tests');unittest.main(module=None)", "-v",
                  *["test_"+s for s in MODULES]], 181, 6),
    ("stock", ["-m","unittest","discover","-s","stock_audit","-v"], 39, 0),
    ("capsule", ["-m","unittest","-v","experiments.tide.140.capsule"], 1, 0),
]:
    log = run(name, *arguments).stderr
    require(f"Ran {expected} test" in log and log.count(" ... skipped ")==skips, name+" test count changed")
    report["tests"][name] = dict(passed=expected-skips, skipped=skips)
for topic in CYCLES:
    path = root/"experiments"/topic
    result = json.loads(run(topic.replace("/","-"), path/"run.py").stdout)
    require(result == json.loads((path/"result.json").read_bytes()), "Mismatch in "+topic)
    report["experiments"][topic] = "matches recorded JSON"
for stage, extra in [("before",[]), ("after",["--candidate",wheel])]:
    data = json.loads(run(stage, "artifacts/cn-274/tools/cursor_274.py","--stage",stage,"--repo",root,*extra).stdout)
    require(data["passed"] and (data["mixed_count"],data["rejected_count"]) ==
            ((8,0) if stage=="before" else (16,16)), "Paging "+stage)
    report["paging"][stage] = {k:data[k] for k in ("modes","mixed_count","rejected_count","passed")}
save("summary.json", report)
print("OK", out)
