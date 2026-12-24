"""R4: открытая история Next. Ретроспективный codemod и семантика метрик MemDev, не официальный тест."""
from __future__ import annotations

import argparse
import io
import json
import random
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from .sandbox import HERE, REPO, digest, environment, ms, packed, size, snapshot

TASKS = (
    ("2d98b5dfb0fd54f07705c9e9c37bc0f8ba92cb91", "publication", "store",
     "def changes(self, after_seq:", "Cursor metadata should be opt-in unless reading a pinned window.",
     "test_store", ("IntegrityCases.test_history_preserves_default_publication_layout",
                    "IntegrityCases.test_history_finite_window_preserves_new_writes_for_next_poll")),
    ("b5c2c6ee390a544f079b1ec01a066fd8bd1aeecf", "fixture", "suggestions",
     "def _summary(output:", "Changed unittest report includes fixture frames. Distinguish failures of setup.",
     "test_suggest_signals", ("SignalDiagnostics",)),
    ("2d143c3863570cd9291905d1e1b9fad9e64fa9a2", "metadata", "mempalace_import",
     "def _note(record:", "Collection constraint must apply to nested metadata as well as root records.",
     "test_archive_roundtrip", ("ArchiveRoundtrip",)),
    ("3eb67d02d8e4f14018e21142f593d51682b8beb6", "spacing", "search",
     "self._expand_name(query)", "Allow runs of horizontal spacing in a short identifier, not line breaks.",
     "test_search_spacing", ("IdentifierSpacing",)),
)
MODES = ("none", "useful", "mixed", "irrelevant", "full")
CHECK = """import json,sys,unittest,io
sys.path.insert(0,'.')
tests = unittest.defaultTestLoader.loadTestsFromNames(json.load(sys.stdin))
r = unittest.TextTestRunner(stream=io.StringIO()).run(tests)
print(json.dumps(dict(ran=r.testsRun, errors=len(r.errors), failures=len(r.failures), skipped=len(r.skipped),
                      failed_tests=[t.id() for t, _ in r.failures+r.errors])))
sys.exit(0 if r.testsRun and r.wasSuccessful() and not r.skipped else 1)
"""
VISIBLE_TEST = r"""import sys
sys.path.insert(0,'.')
from continuum_next.suggestions import _summary
r=_summary('FAIL: case\n  File "task.py", line 7, in setUp\nRan 1 test in 0.01s\nFAILED (failures=1)')
sys.exit(0 if r and r.passed is None else 1)
"""


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO, timeout=30)


def before_tree(parent):
    payload = git("archive", "--format=zip", parent, "continuum_next", "examples/dispatch_rule.py")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return {name: archive.read(name) for name in archive.namelist()
                if name.endswith(".py") and ".." not in name and not name.startswith("/")}


def materialize(root, files):
    for name, raw in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)


def execute(root, args, data=None):
    return subprocess.run([sys.executable, "-B", "-I", "-X", "utf8", *args], cwd=root,
                          env=environment(root), input=packed(data), capture_output=True, timeout=30)


def accept(files, test, source, methods):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        materialize(root, files)
        (root / f"{test}.py").write_bytes(source)
        check = execute(root, ["-c", CHECK], [test + "." + name for name in methods])
        if check.returncode not in (0, 1) or not check.stdout:
            raise RuntimeError("test process failed before reporting")
        return {"exit": check.returncode, **json.loads(check.stdout)}


def perform(files, mode, task, location):
    relevant = dict(title=task["title"], objective=task["objective"], module=location)
    unrelated = dict(title="Writer syntax", objective="New CLI printing", module="continuum_next/cli.py")
    history = {"none": [], "useful": [relevant], "irrelevant": [unrelated],
               "mixed": [unrelated, relevant], "full": [unrelated, relevant]}[mode]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        materialize(root, files)
        (root / "worker.py").write_bytes((HERE / "history_worker.py").read_bytes())
        visibility = snapshot(root)
        before = None
        if task["issue"] == "fixture":
            (root / "visible_test.py").write_text(VISIBLE_TEST, encoding="utf-8", newline="\n")
            before = execute(root, ["visible_test.py"]).returncode
        if mode in {"useful", "mixed", "irrelevant"}:
            setup = execute(root, ["worker.py"], dict(stage="handoff", task=task, history=history))
            if setup.returncode or json.loads(setup.stdout)["stored"] != len(history):
                raise RuntimeError("checkpoint failed")
            request = dict(stage="resume", task=task)
        else:
            trajectory = []
            for item in history:
                trajectory.extend([dict(kind="probe", next_step="inspect", **item),
                                   dict(kind="checkpoint", next_step=item["module"], **item)])
            request = dict(stage="full", task=task, history=trajectory)
        process = execute(root, ["worker.py"], request)
        if process.returncode:
            raise RuntimeError(process.stderr.decode("utf-8", "replace")[-200:])
        result = json.loads(process.stdout)
        if result["module"] != location:
            raise ValueError("unexpected module modified")
        changed = (root / location).read_bytes()
        if changed == files[location] or digest(changed) != result["patch_output"]:
            raise ValueError("unchanged or corrupted patch")
        if before is not None:
            result["visible_test"] = [before, execute(root, ["visible_test.py"]).returncode]
        result.update(history_events=len(history), source_sha256=visibility, profile_bytes=size(root),
                      input_sha256=digest(packed([request, history])))
        return changed, result


def memdev(rows):
    # Формула все пары, в данном proxy ровно один детерминированный запуск каждой ветви.
    by_case = {(row["issue"], row["history"]): row["solved"] for row in rows}
    keys = sorted({row["issue"] for row in rows})
    if len(by_case) != len(rows) or len(rows) != len(keys) * len(MODES) or not rows:
        raise ValueError("incomplete or duplicate assignment")
    summary = {}
    for mode in MODES:
        baseline = [by_case[key, "none"] for key in keys]
        other = [by_case[key, mode] for key in keys]
        summary[mode] = dict(n=len(keys), resolved=sum(other) / len(keys),
                             rescue=sum((1 - b) * m for b, m in zip(baseline, other)) / len(keys),
                             harm=sum(b * (1 - m) for b, m in zip(baseline, other)) / len(keys),
                             reads=sum(row.get("candidates_read", 0) for row in rows if row["history"] == mode))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(exist_ok=False, parents=True)
    seed = 20261224
    rng = random.Random(seed)
    manifest = dict(seed=seed, level=3, conditions="retrospective scripted replay; no human or model",
                    modes=MODES, tasks=TASKS, worker=digest((HERE / "history_worker.py").read_bytes()),
                    driver=digest(Path(__file__).read_bytes()), assignments=len(TASKS) * len(MODES))
    (out / "plan.json").write_bytes(packed(manifest) + b"\n")
    rows, controls = [], []
    for commit, issue, module, anchor, objective, test, methods in TASKS:
        started = time.perf_counter()
        parent = git("rev-parse", commit + "^").decode().strip()
        old = before_tree(parent)
        location = f"continuum_next/{module}.py"
        task = dict(title=issue + " behavior", objective=objective, issue=issue, anchor=anchor)
        candidates = []
        for mode in rng.sample(MODES, len(MODES)):
            begin = time.perf_counter()
            row = dict(issue=issue, history=mode, parent=parent, solved=False, human_minutes=None,
                       tokens=0, usd=0, status="error")
            try:
                result, trace = perform(old, mode, task, location)
                row.update(trace)
            except (ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                result = None
                row["error"] = str(exc)[:240]
            row["preparation_ms"] = ms(begin)
            candidates.append((result, row))
        # Никаких будущих тестов или файлов исправленной версии в каталоге исполнителя.
        test_source = git("show", f"{commit}:tests/{test}.py")
        future = git("show", f"{commit}:{location}")
        base = accept(old, test, test_source, methods)
        reference = accept({**old, location: future}, test, test_source, methods)
        controls.append(dict(issue=issue, parent=parent, commit=commit, baseline=base, historical=reference,
                             file=location, initial_sha256=digest(old[location]), future_sha256=digest(future),
                             acceptance_sha256=digest(test_source), elapsed_including_workers_ms=ms(started)))
        for result, row in candidates:
            begin = time.perf_counter()
            if result is not None:
                check = accept({**old, location: result}, test, test_source, methods)
                row.update(status="ok", acceptance=check, solved=check["exit"] == 0,
                           identical_to_future=(future == result))
            row["elapsed_ms"] = row["preparation_ms"] + ms(begin)
            rows.append(row)
            with (out / "trials.jsonl").open("ab") as stream:
                stream.write(packed(row) + b"\n")
        print(issue, base, reference, flush=True)
    report = dict(controls=controls, history_metrics=memdev(rows), protocol="MemDev proxy, 1 run per history")
    (out / "results.json").write_bytes(packed(report) + b"\n")
    print(report["history_metrics"])


if __name__ == "__main__":
    main()
