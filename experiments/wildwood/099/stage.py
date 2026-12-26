"""Исполняются только перечисленные снимки 12 опытов из коммита лабораторий."""
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = "fae365f2c82028ce0e4118cf8c3a3ac89815ecd7"
TARGETS = {
    4: "applicability.evaluate", 6: "ledger.publish", 22: "planning.recommend",
    23: "selection.select_claims", 33: "planning_report.explain", 41: "planning.recommend",
    49: "planning_history._count_votes", 51: "ledger.publish", 54: "freshness.apply",
    64: "planning.recommend", 65: "next_step._next_check", 79: "selection.select_claims",
}


def snapshot(number, filename):
    if number not in TARGETS or filename not in ("run.py", "record.json", "result.json"):
        raise ValueError("неизвестный вход")
    ref = f"{ARCHIVE}:experiments/wildwood/{number:03}/{filename}"
    return subprocess.check_output(["git", "show", ref]).decode("utf-8")


def program(number):
    tree = ast.parse(snapshot(number, "run.py"))
    imports = {node.module: [a.name for a in node.names]
               for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
               and (node.module or "").startswith(("test_", "continuum_next."))}
    return imports


CHILD = """
import contextlib, io, json, pathlib, runpy, sys
root = pathlib.Path.cwd()
sys.path[:0] = [str(root), str(root / "tests")]
calls = set()

def observe(frame, event, result):
    if event == "call":
        module = frame.f_globals.get("__name__") or ""
        if module.startswith("continuum_next."):
            calls.add(module[15:] + "." + frame.f_code.co_name)

out = io.StringIO()
with contextlib.redirect_stdout(out):
    sys.setprofile(observe)
    try:
        runpy.run_path(sys.argv[1], run_name="__main__")
    finally:
        sys.setprofile(None)
print(json.dumps([sorted(calls), json.loads(out.getvalue())]))
"""


def measure(number):
    with tempfile.TemporaryDirectory() as work:
        script = Path(work) / "experiments" / "wildwood" / str(number) / "run.py"
        script.parent.mkdir(parents=True)
        script.write_text(snapshot(number, "run.py"), encoding="utf-8")
        raw = subprocess.check_output([sys.executable, "-B", "-X", "utf8", "-c", CHILD, str(script)],
                                      cwd=ROOT, timeout=30)
        calls, result = json.loads(raw)
    if result != json.loads(snapshot(number, "result.json")):
        raise ValueError(f"{number}: трассировка изменила результат")
    return set(calls)
