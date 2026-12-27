"""Verify the extracted handoff, archived metrics and the paired summarizer. No repo needed."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REV = "c853099725d0c320210fe4efa4dac33869977eb6"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def read(path):
    return json.loads((ROOT / path).read_bytes())


def verify():
    seen = set()
    for line in (ROOT / "SHA256SUMS").read_text("utf-8").splitlines():
        expected, rel = line.split("  ", 1)
        p = (ROOT / rel).resolve()
        require(ROOT in p.parents and rel not in seen, "Unexpected manifest entry")
        require(sha256(p.read_bytes()).hexdigest() == expected, f"Bad checksum {rel}")
        seen.add(rel)
    require({"TASK.md","PROMPT.txt","README.md","scripts/replay.py","scripts/verify.py",
             "protocol/A.md","protocol/B.md","protocol/C.md","protocol/TEAM.md",
             "protocol/COMMON.md","tests/test_paired.py"} <= seen, "Incomplete package")
    for p in seen:
        if p.endswith(".json"):
            read(p)
    run = read("checks/replay.json")
    base = read("baseline/results/summary.json")
    a,b,c = (read("checks/"+n+".json") for n in ("transfer-sensitivity","wildwood-100","tide-170"))
    config = read("protocol/registration.template.json")
    require({run["revision"],base["expected_revision"],a["snapshot"],b["revision"],c["revision"],
             config["baseline"]} == {REV}, "Revision mismatch")
    require(run["input_files"]==len(read("checks/inputs.json"))==198 and run["baseline_summary_matches"]
            and len(run["matched_experiments"])==7 and set(run["matched_experiments"])==set(base["experiments"]),
            "Unexpected replay scope")
    require(sum(s["passed"] for s in base["tests"].values())==215 and base["tests"]["selected"]["skipped"]==6
            and not run["mcp"] and not run["new_external_experiments"], "Test summary mismatch")
    require(base["paging"]["before"]["mixed_count"]==8 and base["paging"]["after"]["rejected_count"]==16,
            "Cursor summary")
    require(a["tide_124"]["full"]==read("baseline/results/tide-124.json")["totals"]
            and a["mirage_097"]["full"]["hits"]==read("baseline/results/mirage-097.json")["total"],
            "A: inconsistent totals")
    require(b["ok"] and b["changed"]==9 and b["costs"]["receipt"]==dict(reruns=12,miss=0,extra=3)
            and b["silent_copy_outside_32"]==dict(changed=True,keys_read=[]),"B: unexpected outcome")
    require(c["ok"] and c["shared_tasks"]==4 and c["additional_probes"]["empty_matches"]=="IndexError"
            and [c["cases"][k]["measured"]["worlds"] for k in ("task_id","control_id")]==[2255,2752],
            "C: unexpected historical outcome")
    subprocess.run([sys.executable,"-B","-S","-X","utf8","-m","unittest","discover","-s","tests"],
                   cwd=ROOT,check=True)
    print(f"OK: {len(seen)} listed files, baseline and A/B/C summaries. No repository replay.")


if __name__=="__main__":
    try:
        verify()
    except (OSError,ValueError,KeyError,subprocess.CalledProcessError) as e:
        sys.exit(f"FAIL: {e}")
