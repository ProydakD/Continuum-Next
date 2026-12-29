"""Сопоставить передачу задач через CLI с состоянием двух реальных worktree."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def git(cwd, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={cwd / 'no-hooks'}", *args],
        cwd=cwd, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        timeout=15, encoding="utf-8").strip()


def compare(root, package):
    main, linked = root / "main", root / "linked"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "schema").write_bytes(b"integer")
    git(main, "add", "schema")
    git(main, "commit", "-qm", "base")
    git(main, "worktree", "add", "-q", "--detach", str(linked))
    (main / "schema").write_bytes(b"string")
    (linked / "schema").write_bytes(b"decimal")

    def cli(cwd, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", "-P", "-m", "continuum_next", "--auto", "--home",
             str(root / "profile"), "--actor", "developer", "--json", *args],
            cwd=cwd, env={**os.environ, "PYTHONPATH": str(package), "PYTHONUTF8": "1"}, timeout=30))

    def create(cwd):
        return cli(cwd, "new", "Schema", "--objective", "Check type", "--next", "Edit schema")["id"]

    transfers = []
    counts = Counter(list=0, show=0, list_warnings=0, show_warnings=0)

    def save(cwd, task, manual_task):
        project = cli(cwd, "project")
        head = git(cwd, "rev-parse", "HEAD")
        assert project["git_head"] == head
        pair = f"{project['checkout_id']} {head}"
        for key, result in [(task, "Edited"), (manual_task, f"Edited {pair}")]:
            cli(cwd, "claim", key, "--rev", "1")
            cli(cwd, "save", key, "--rev", "2", "--result", result, "--next", "Test schema")
        transfers.append((cwd, head, (cwd / "schema").read_bytes(), task, manual_task))

    def read(cwd):
        project = cli(cwd, "project")
        head = git(cwd, "rev-parse", "HEAD")
        assert project["git_head"] == head
        tasks = {item["id"]: item for item in cli(cwd, "list")["tasks"]}
        for writer, commit, schema, key, manual_task in transfers:
            expected = (writer != cwd, commit != head)
            counts["reads"] += 1
            counts["moved"] += any(expected)
            counts["different_file_same_head"] += (commit == head and schema != (cwd / "schema").read_bytes())
            _, checkout_id, manual_head = tasks[manual_task]["result"].split()
            manual = (checkout_id != project["checkout_id"], manual_head != head)
            assert manual == expected
            counts["manual"] += 1
            counts["version_warning"] += tasks[key]["version"] != head
            counts["version_miss"] += any(expected) and tasks[key]["version"] == head
            counts["version_false_alarm"] += not any(expected) and tasks[key]["version"] != head
            for command, task in (("list", tasks[key]), ("show", cli(cwd, "show", key)["task"])):
                source = task.get("checkpoint_origin")
                if source is not None:
                    assert (source["checkout_id"], source["git_head"]) == (checkout_id, commit)
                    assert (source["checkout_changed"], source["head_changed"]) == expected
                    counts[command] += 1
                    counts[command + "_warnings"] += any(expected)

    later = create(main), create(main)
    for cwd in (main, linked):
        save(cwd, create(cwd), create(cwd))
    for cwd in (main, linked):
        read(cwd)
    (main / "release").write_bytes(b"2")
    git(main, "add", "release")
    git(main, "commit", "-qm", "release")
    save(main, *later)
    for cwd in (main, linked):
        read(cwd)
    assert cli(main, "audit")["events"] == 18
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        compare(Path(work).resolve(), args.package_root.resolve())
