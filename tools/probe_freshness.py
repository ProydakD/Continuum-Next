"""Один вход для 0.3 и 1.0: изменившийся экспорт нельзя принять за проверенный."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


project = Path(sys.argv[1]).resolve()


def run(*args, expected=0):
    p = subprocess.run([sys.executable, "-B", "-m", "continuum_next", "--db", str(db),
                        "--actor", "auditor", "--json", *args], cwd=project, encoding="utf-8",
                       capture_output=True, timeout=30, env={**os.environ, "PYTHONPATH": ""})
    if p.returncode != expected:
        raise RuntimeError(f"{args[0]}: exit {p.returncode}: {p.stderr}")
    return json.loads(p.stdout) if p.stdout else {}


with tempfile.TemporaryDirectory() as work:
    db = Path(work) / "probe.sqlite3"
    csv = db.with_suffix(".csv")
    csv.write_bytes(b"items\n16\n")
    entries = [
        {"kind": "claim", "id": "count", "text": "16 units in export"},
        {"kind": "claim", "id": "match", "text": "Export reconciled", "requires": ["count"]},
        {"kind": "claim", "id": "other", "text": "Independent check"},
        {"kind": "evidence", "id": "file", "claim": "count", "source": "export", "text": "16",
         "stance": "supports"},
        {"kind": "evidence", "id": "check", "claim": "match", "source": "audit", "text": "16=16",
         "stance": "supports"},
        {"kind": "evidence", "id": "ok", "claim": "other", "source": "other", "text": "OK",
         "stance": "supports"},
    ]
    publication = db.with_suffix(".json")
    publication.write_text(json.dumps(entries), encoding="utf-8")
    task = run("new", "Export", "--objective", "Audit", "--next", "Count")["id"]
    run("claim", task, "--rev", "1")
    run("save", task, "--rev", "2", "--entries", str(publication), "--attach", f"file={csv}",
        "--result", "16", "--next", "Verify", "--keep")
    print("16 bytes_match:", run("check-file", task, "file", str(csv))["bytes_match"])
    csv.write_bytes(b"items\n15\n")
    result = run("check-file", task, "file", str(csv), "--record", "--rev", "3",
                 "--conditions", "warehouse A", expected=2)
    if not result:  # В 0.3 отсутствует регистрация; проверяем штатной командой этой версии.
        run("check-file", task, "file", str(csv), expected=2)
    print("15 mismatch exit=2; recorded:", bool(result.get("recorded")))
    now = run("show", task)
    revision = now["task"]["revision"]
    print("before:", [c["state"] for c in run("show", task, "--at", "3")["claims"]])
    print("after: ", [c["state"] for c in now["claims"]])
    print("allowed:", [r["id"] for r in run("select", task, "match", "other")["included"]])
    publication.write_text(json.dumps([
        {"kind": "evidence", "id": "counter", "claim": "count", "source": "B", "text": "15",
         "stance": "contradicts"},
        {"kind": "withdraw", "target": "counter", "reason": "wrong bench"},
    ]), encoding="utf-8")
    run("save", task, "--rev", str(revision), "--entries", str(publication),
        "--result", "Withdrawn", "--next", "Retry", "--keep")
    print("after withdrawal:", [c["state"] for c in run("show", task)["claims"]])
    outcome = run("finish", task, "--rev", str(revision + 1), "--conclusion", "match",
                  "--result", "old audit", expected=3 if result.get("recorded") else 0)
    print("finish:", outcome.get("status", "blocked (exit=3)"))
