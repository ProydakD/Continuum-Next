"""Запускать Python из временного venv после установки wheel, не из исходников."""
import json
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import continuum_next
from continuum_next.compact import expand_context


def run(root: Path, *command: str, expected: int = 0) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PYTHON"))}
    result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=30)
    if result.returncode != expected:
        raise AssertionError((command[0], result.returncode, result.stderr.decode("utf8", errors="replace")))
    return result.stdout.strip()


def check(folder: Path) -> None:
    project, linked, profile = (folder / name for name in ("тестовый проект", "linked", "private"))
    project.mkdir()
    git = ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(folder / "no-hooks"))
    run(project, *git, "init", "-q")
    run(project, *git, "commit", "-q", "--allow-empty", "-m", "A")
    initial = run(project, *git, "rev-parse", "HEAD").decode("ascii")
    run(project, *git, "worktree", "add", "-q", "--detach", str(linked), initial)
    cli = (sys.executable, "-I", "-B", "-X", "utf8", "-m", "continuum_next",
           "--auto", "--home", str(profile), "--json")

    def request(*args, cwd=project):
        return json.loads(run(cwd, *cli, *args))

    info = request("project")
    other = request("project", cwd=linked)
    assert info["project_id"] == other["project_id"] and info["checkout_id"] != other["checkout_id"]
    assert info["git_head"] == initial and not profile.exists()
    ids = []
    for n in range(7):
        cmd = ("remember", f"refresh_token {n}", "--text", f"Поле {n}", "--source", "fixture",
               "--conditions", "test", "--observation", "Измерение", "--version")
        note = request(*cmd, initial.upper())
        assert note["created"] and not request(*cmd, initial, cwd=linked)["created"]
        ids.append(note["task_id"])
    prefix = ("context", "refresh-token", "--semantic", "--for-use", "--limit", "2",
              "--fit-compact", "--max-bytes", "2048", "--page")
    token, seen = "first", []
    while token:
        raw = run(project, *cli, *prefix, token)
        assert len(raw) <= 2048
        page = expand_context(json.loads(raw))
        if token == "first":
            first_token = page["next_page"]
        token = page["next_page"]
        for card in page["matches"]:
            assert card["claims"][0]["action"] == "use" and card["task_id"] not in seen
            seen.append(card["task_id"])
        assert len(seen) <= len(ids) and (page["matches"] or not token)
    assert seen == ids[::-1]
    snapshot = request("list", "--all")
    request("new", "После среза", "--objective", "Контроль", "--next", "Проверка")
    run(project, *cli, *prefix, first_token, expected=2)
    pinned = request("list", "--all", "--at-seq", str(snapshot["cursor"]))
    assert [t["id"] for t in pinned["tasks"]] == seen
    assert pinned["latest_seq"] == 22 and all(t["lease_active"] is None for t in pinned["tasks"])
    run(project, *git, "commit", "-q", "--allow-empty", "-m", "B")
    for cwd, action in ((project, "recheck"), (linked, "use")):
        fresh = request("recall", "refresh_token", cwd=cwd)
        assert all(m["claims"][0]["action"] == action for m in fresh["current"]["matches"])
        assert len(fresh["current"]["matches"]) == 5
    assert request("audit")["events"] == 22
    assert request("demo", "--scenario", "impact")["affected_tasks"] == 10


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    assert version("continuum-next") == continuum_next.__version__ == "2.2.0"
    assert Path(sys.prefix).resolve() in Path(continuum_next.__file__).resolve().parents
    with tempfile.TemporaryDirectory() as work:
        check(Path(work).resolve())
    print("wheel 2.2.0: 2 worktrees, 7 notes, 22 events, pinned list, restart, HEAD, demo OK")
