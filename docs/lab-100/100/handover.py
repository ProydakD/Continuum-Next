"""Три Python с установленным wheel: автор → резервная копия → читатель."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile


def check(condition, message):
    if not condition:
        raise ValueError(message)


def transfer(folder, author, operator, reader):
    def cli(py, db, *args):
        response = subprocess.run([py, "-I", "-B", "-m", "continuum_next", "--json", "--db", db, *args],
                                  cwd=folder, capture_output=True, encoding="utf-8", check=True, timeout=30)
        return json.loads(response.stdout)

    original, copy = folder / "export.db", folder / "copy.db"
    demo = subprocess.check_output([author, "-I", "-B", "-m", "continuum_next", "--json", "demo",
                                    "--scenario", "export", "--save-as", original], cwd=folder, timeout=30)
    key = json.loads(demo)["task"]["id"]
    before = sha256(original.read_bytes()).digest()
    audit = cli(author, original, "audit")
    diff = ("task-diff", key, "--from", "5", "--to", "7")
    reference = cli(author, original, *diff)
    history = folder / "history.jsonl"
    receipt = cli(author, original, "export-history", key, history)
    cli(operator, original, "backup", copy)
    check(cli(operator, copy, *diff) == reference, "backup changed the comparison")
    cli(operator, copy, "reindex", "--staged")
    restored = cli(reader, copy, *diff)
    check(cli(reader, copy, "audit") == audit and restored == reference, "different projections")
    check(cli(reader, copy, "status")["index_ready"], "index missing")
    check(cli(reader, copy, "check-history", key, history)["sha256"] == receipt["sha256"], "history changed")
    changes = {row["id"]: row["after"]["state"] for row in restored["claims"]}
    check(changes == {"count": "stale", "match": "needs_revalidation"}, "dependency lost")
    check(restored["evidence"][0]["id"] == "sample", "missing recheck")
    decision = cli(reader, copy, "select", key, "match", "format")
    check([row["id"] for row in decision["included"]] == ["format"], "wrong selection")
    check([row["id"] for row in decision["excluded"]] == ["match"], "stale conclusion missing")
    check(sha256(original.read_bytes()).digest() == before, "source changed")
    return {"changes": changes, "included": ["format"], "excluded": ["match"], "events": audit["events"],
            "history_bytes": receipt["bytes"], "same_history": True, "source_unchanged": True, "index_ready": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python", type=Path, nargs=3)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(transfer(Path(work), *(p.absolute() for p in args.python)), sort_keys=True))
