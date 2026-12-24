"""Автономная установка wheel и передача задачи между чистыми CLI-процессами."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

from experiments.cn_ops_scale import require


def check_install(work: Path, repo: Path) -> dict:
    source, wheels, env = work / "package", work / "wheels", work / "env"
    modules = source / "continuum_next"
    modules.mkdir(parents=True)
    for path in (repo / "continuum_next").glob("*.py"):
        shutil.copyfile(path, modules / path.name)
    for name in ("README.md", "pyproject.toml"):
        shutil.copyfile(repo / name, source / name)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    setup, steps = [], []

    def run(interpreter, *args, cwd=work):
        begin = perf_counter()
        raw = subprocess.check_output([interpreter, "-B", "-I", "-X", "utf8", *map(str, args)],
                                      cwd=cwd, timeout=100, env=dict(os.environ, SOURCE_DATE_EPOCH="1700000000"))
        return raw, round(perf_counter() - begin, 4)

    pip = ["-m", "pip", "--isolated", "--no-cache-dir", "--disable-pip-version-check"]
    _, seconds = run(sys.executable, *pip, "wheel", "--no-index", "--no-build-isolation", "--no-deps",
                     "--wheel-dir", wheels, ".", cwd=source)
    setup.append(dict(action="wheel", seconds=seconds))
    wheel, = wheels.glob("*.whl")
    _, seconds = run(sys.executable, "-m", "venv", env)
    setup.append(dict(action="venv", seconds=seconds))
    _, seconds = run(python, *pip, "install", "--no-deps", "--no-index", wheel)
    setup.append(dict(action="install", seconds=seconds))
    raw, _ = run(python, repo / "tools/check_wheel_24.py", wheel)
    audit = json.loads(raw)
    require(audit["wheel_sha256"] == sha256(wheel.read_bytes()).hexdigest(), "wrong wheel")

    project = work / "demo"
    project.mkdir()
    (project / "pyproject.toml").write_text("[tool.demo]\n", encoding="utf-8", newline="\n")
    with tempfile.TemporaryDirectory(dir=work) as profile:
        def cli(actor, command, *args):
            output, seconds = run(python, "-m", "continuum_next", "--auto", "--home", profile,
                                  "--actor", actor, "--json", command, *args, cwd=project)
            steps.append(dict(actor=actor, command=command, seconds=seconds))
            return json.loads(output)

        task = cli("qa", "new", "Inventory", "--version", "v1", "--objective", "Check", "--next", "Plan")["id"]
        cli("qa", "claim", task, "--rev", 1)
        signals = repo / "examples/suggestions.json"
        preview = cli("qa", "suggest", task, "--signals", signals)
        require(not preview["recorded"] and preview["groups"][0] == dict(id=0, signals=[0, 3, 4]), "wrong group")
        saved = cli("qa", "save", task, "--rev", preview["revision"], "--signals", signals, "--accept",
                    preview["digest"], "--group", 0, "--result", "Checked", "--next", "Review latency")
        require(saved["recorded"] and saved["selected_groups"] == [0], "group not committed")
        current, = cli("reader", "list", "--lease", "available")["tasks"]
        packet = cli("reader", "show", current["id"])
        claim, hypothesis = packet["claims"]
        require(current["id"] == task and packet["task"]["next_step"] == "Review latency"
                and claim["state"] == "supported" and hypothesis["state"] == "proposed"
                and hypothesis["requires"] == [claim["id"]], "handoff incomplete")
        first = len(steps)

        cli("reader", "claim", task, "--rev", current["revision"])
        binding = dict(check="renamed_count", source="ci:export-44", conditions="linux", project_version="v1")
        report, changes = project / "renamed.json", project / "owner.json"
        report.write_bytes(json.dumps([dict(binding, output="3 passed in 0.41s")]).encode())
        changes.write_bytes(json.dumps([dict(binding, claim=claim["id"])]).encode())
        inputs = ["--signals", report, "--bindings", changes]
        corrected = cli("reader", "suggest", task, *inputs)
        row, = corrected["candidates"]
        require(row["claims"] == [claim["id"]] and row["auto_blocked"] == "manual_binding", "wrong binding")
        cli("reader", "save", task, "--rev", corrected["revision"], *inputs, "--accept", corrected["digest"],
            "--group", 0, "--result", "Rebound", "--next", "Continue")
        verified = cli("qa", "show", task)
        require(len(verified["claims"]) == 2 and verified["claims"][0]["support_sources"] == 2,
                "correction created a duplicate")
    require(not Path(profile).exists(), "temporary profile left behind")
    return dict(audit=audit, setup=setup, actions=steps, cli_to_handoff=first,
                setup_and_cli_to_handoff=len(setup) + first, correction_calls=len(steps) - first,
                human_time=None, profile_removed=True, report_sha256=sha256(signals.read_bytes()).hexdigest())
