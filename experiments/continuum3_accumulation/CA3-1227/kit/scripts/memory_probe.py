#!/usr/bin/env python3
"""Offline persistence smoke test. Use Python 3.11+ with MemPalace installed."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

CASES = (("quartzgate", 17), ("lunarhatch", 23))
VERSIONS = {"mempalace": "3.12.0", "chromadb": "1.5.9", "continuum_next": "2.7.4"}


class CheckError(Exception):
    """Only fixed diagnostic labels, never content, paths or environment."""


def check(ok, label):
    if not ok:
        raise CheckError(label)


def continuum(repo, home, write, key, other, value, note):
    sys.path.insert(0, str(repo))
    import continuum_next
    from continuum_next.cli import execute, parser

    check(Path(continuum_next.__file__).resolve().parent == repo / "continuum_next",
          "wrong_continuum_import")
    check(continuum_next.__version__ == VERSIONS["continuum_next"], "continuum_version")
    base = ["--auto", "--home", str(home / "continuum"), "--json"]

    def call(*args):
        return execute(parser().parse_args([*base, *args]))

    def recall(term, revision="r1"):
        return call("recall", term, "--version", revision, "--conditions", "qa",
                    "--require-match", "--no-archive")["current"]

    project = call("project")
    check(Path(project["root"]) == Path.cwd() and
          Path(project["db"]).resolve().is_relative_to(home), "wrong_project")
    if write:
        check(not project["initialized"], "dirty_project")
        row = call("remember", key, "--text", note, "--source", "limits.toml",
                   "--observation", f"{key} = {value}", "--version", "r1",
                   "--project-version", "r1", "--conditions", "qa")
        check(row["created"] and row["recorded_state"] == "supported", "remember")
        return
    check(project["initialized"], "missing_project")
    hit, = recall(key)["matches"]
    claim, = hit["claims"]
    check(claim["action"] == "use" and claim["usable"] and claim["text"] == note
          and claim["evidence"][0]["source"] == "limits.toml", "recall")
    wrong = recall(other)
    check(wrong["match_status"] == "insufficient" and wrong["matches"] == [], "foreign_hit")
    changed, = recall(key, "r2")["matches"]
    stale, = changed["claims"]
    check(changed["task_id"] == hit["task_id"] and stale["action"] == "recheck"
          and not stale["usable"] and "text" not in stale, "version_recheck")


def palace(home, write, key, other, note):
    from importlib.metadata import version
    for package in ("mempalace", "chromadb"):
        check(version(package) == VERSIONS[package], package + "_version")
    from mempalace.palace import get_collection
    from mempalace.backends.registry import reset_backends

    path = home / "palace"
    try:
        db = get_collection(str(path), collection_name="mempalace_drawers",
                            create=write, backend="sqlite_exact")
        check((path / "sqlite_exact.sqlite3").is_file(), "wrong_backend")
        if write:
            check(db.count() == 0, "dirty_palace")
            # Required payload for sqlite_exact.add. Never used to rank results.
            db.add(ids=[key], documents=[note], embeddings=[[1.0, 0.0]],
                   metadatas=[dict(wing="project", room="limits", source_file="limits.toml")])
        check(db.count() == 1, "palace_count")
        if not write:
            hit, = db.lexical_search(query=key).hits
            check(hit.id == key and hit.document == note and
                  hit.metadata["source_file"] == "limits.toml", "lexical_read")
            check(not db.lexical_search(query=other).hits, "foreign_hit")
    finally:
        reset_backends()


def worker(repo, arm, phase, index):
    network = []

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                     "socket.sendto", "socket.sendmsg"}:
            network.append(event)
            raise CheckError("network_attempt")

    sys.addaudithook(offline)
    try:
        home = Path.home().resolve()
        key, value = CASES[int(index)]
        other = CASES[1 - int(index)][0]
        write = phase == "write"
        note = f"{key} retry window is {value} seconds."
        if arm == "B":
            path = home / "handoff.md"
            body = f"# Limits and retry\n\n- {note}\n- Source: limits.toml (r1, qa)\n"
            if write:
                with path.open("x", encoding="utf-8") as f:
                    f.write(body)
            else:
                saved = path.read_text(encoding="utf-8")
                check(saved == body and other not in saved, "note_mismatch")
        elif arm == "C":
            palace(home, write, key, other, note)
        elif arm == "D":
            continuum(Path(repo), home, write, key, other, value, note)
        else:
            raise CheckError("unknown_arm")
        check(not network, "network_attempt")
    except Exception as exc:
        print(str(exc) if isinstance(exc, CheckError) else type(exc).__name__)
        return 1
    print("ok")
    return 0


def environment(home):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC") if k in os.environ}
    env.update(PATH=os.defpath, LANG="C.UTF-8", HOME=str(home), USERPROFILE=str(home),
               APPDATA=str(home / "app"), LOCALAPPDATA=str(home / "local"),
               TEMP=str(home), TMP=str(home), TMPDIR=str(home),
               XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
               XDG_DATA_HOME=str(home / "data"), XDG_STATE_HOME=str(home / "state"),
               MEMPALACE_CONFIG_DIR=str(home / "config" / "mempalace"),
               MEMPALACE_BACKEND="sqlite_exact", MEMPALACE_PALACE_PATH=str(home / "palace"),
               HF_HUB_OFFLINE="1", ANONYMIZED_TELEMETRY="False", OPENBLAS_NUM_THREADS="1")
    return env


def run(repo, report):
    check((repo / "continuum_next" / "cli.py").is_file(), "missing_source")
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-c",
               "import sys,runpy; sys.exit(runpy.run_path(sys.argv[1])['worker'](*sys.argv[2:]))",
               str(Path(__file__).resolve()), str(repo)]
    with tempfile.TemporaryDirectory(prefix="memory-probe-") as root:
        work = Path(root).resolve() / "project"
        work.mkdir()
        (work / "limits.toml").write_text("".join(f"{k} = {v}\n" for k, v in CASES),
                                          encoding="utf-8")
        for arm in "BCD":
            for phase in ("write", "read"):
                for index in ("0", "1"):
                    report["stage"] = f"{arm}.{phase}.{index}"
                    home = work.parent / (arm + index)
                    if phase == "write":
                        home.mkdir(mode=0o700)
                    result = subprocess.run([*command, arm, phase, index], cwd=work,
                                            env=environment(home), stdin=subprocess.DEVNULL,
                                            capture_output=True, timeout=60)
                    status = result.stdout.decode("utf-8", errors="replace").strip()
                    if result.returncode or status != "ok":
                        error = status if status.isidentifier() and len(status) < 50 else "child_failed"
                        raise CheckError(error)
            report["checks"][arm] = {"fresh_process_reads": 2, "foreign_profile_misses": 2}
            if arm == "D":
                report["checks"][arm]["r2_recheck_text_hidden"] = 2
    report.pop("stage")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    args = parser.parse_args()
    report = {"scope": "disposable persistence checks only", "research_result": False,
              "required_versions": VERSIONS, "checks": {"A": "no external store, not tested"},
              "C_mode": "sqlite_exact.add with fixed vector, lexical_search only",
              "D_mode": "CLI parser/execute, auto, remember/recall, explicit versions",
              "status": "FAIL"}
    try:
        run(args.repo.resolve(), report)
        report["status"] = "PASS"
    except Exception as exc:
        report["error"] = str(exc) if isinstance(exc, CheckError) else type(exc).__name__
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
