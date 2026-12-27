import json
import subprocess


def read(path):
    return subprocess.check_output(["git", "show", "3a726c1:" + path]).decode("utf8")

import sys
from subprocess import PIPE, Popen


def producer():
    report = json.load(sys.stdin)
    for check, ok in report.items():
        print(check, int(ok))
    return 2 if sys.argv[2] == "crash" else int(not all(report.values()))


def consumer():
    seen = [line.split()[1] for line in sys.stdin if line.split()[0] in sys.argv[2:]]
    return int(not seen or "0" in seen)


if len(sys.argv) > 1:
    sys.exit(producer() if sys.argv[1] == "source" else consumer())

records = json.loads(read("examples/suggestions-auto.json"))
checks = {r["check"]: (r["output"].startswith("3 passed") if "output" in r
                       else r["expected"] == r["actual"]) for r in records}
assert len(checks) == 2
cmd = [sys.executable, "-B", __file__]
cases = []
for mask in [1, 2, 3]:
    report = {k: v for i, (k, v) in enumerate(checks.items()) if mask & (1 << i)}
    selections = [[k] for k in report]
    if len(report) > 1:
        selections.append(list(report))
    for selection in selections:
        cases.append((report, selection, "normal"))
cases.append((checks, [k for k in checks if checks[k]], "crash"))
results = []
for report, keep, mode in cases:
    with Popen(cmd + ["source", mode], stdin=PIPE, stdout=PIPE) as src:
        with Popen(cmd + ["filter", *keep], stdin=src.stdout) as dest:
            src.stdout.close()
            src.stdin.write(json.dumps(report).encode())
            src.stdin.close()
            last = dest.wait()
            first = src.wait()
    expected = all(report.values()) and mode != "crash"
    results.append(dict(mode=mode, expected=expected, codes=[first, last]))
print(json.dumps(dict(cases=results,
                      last_errors=sum((r["codes"][1] == 0) != r["expected"] for r in results),
                      joint_errors=sum((not any(r["codes"])) != r["expected"] for r in results))))
