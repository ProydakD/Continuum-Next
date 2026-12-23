"""Передача A → B → C между тремя установленными клиентами, без пользовательского профиля."""
import argparse
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import subprocess
import tempfile

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ENVIRONMENT = """import continuum_next, json, sqlite3, sys
from pathlib import Path
installed = Path(continuum_next.__file__).resolve()
if sys.prefix == sys.base_prefix or not installed.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit("use a venv with an installed wheel")
print(json.dumps(dict(python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                      package=continuum_next.__version__)))
"""


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


class Client:
    def __init__(self, path, actor, folder, package="2.4.0"):
        self.command = [str(path.absolute()), "-I", "-B", "-X", "utf8"]
        self.folder = folder
        self.actor = actor
        self.versions = json.loads(subprocess.check_output(
            [*self.command, "-c", ENVIRONMENT], cwd=folder, timeout=30))
        require(self.versions["package"] == package, f"expected the {package} package")

    def __call__(self, *args, error=None):
        cmd = [*self.command, "-m", "continuum_next", "--json", "--actor", self.actor,
               "--db", str(self.folder / "journal.db"), *map(str, args)]
        result = subprocess.run(cmd, cwd=self.folder, capture_output=True, encoding="utf-8", timeout=30)
        status = {None: 0, "ConflictError": 3, "IntegrityError": 2}[error]
        require(result.returncode == status, f"{self.actor} {args[0]}: {result.returncode} {result.stderr}")
        if error is not None:
            require(not result.stdout and result.stderr.startswith(error + ":"), result.stderr)
            return result.stderr.strip()
        require(not result.stderr, result.stderr)
        return json.loads(result.stdout)


def transfer(a, b, c):
    task = a("new", "Замер S1", "--objective", "Проверить SLA", "--next", "Сверить часы")["id"]
    a("claim", task, "--rev", 1)
    a("save", task, "--rev", 2, "--result", "139 мс", "--next", "Повтор",
      "--entries", EXAMPLES / "initial.json")
    snapshot = a.folder / "ревизия 3.jsonl"
    exported = a("export-history", task, snapshot)
    first = a("history", "--task", task, "--limit", 1)
    require(exported["revision"] == first["cursor"] == 3 and first["has_more"], "snapshot at 3")

    available = b("list", "--lease", "available")["tasks"]
    require([t["id"] for t in available] == [task], "handoff A to B")
    b("claim", task, "--rev", available[0]["revision"])
    b("save", task, "--rev", 4, "--result", "Обнаружен дрейф", "--next", "Перепроверить",
      "--entries", EXAMPLES / "challenge.json")
    latest = b("audit")
    stale = c("claim", task, "--rev", 3, error="ConflictError")
    require("revision is 5" in stale and c("audit") == latest, "failed revision check")
    rest = c("history", "--task", task, "--after", first["next_seq"], "--at-seq", first["cursor"])
    pinned = first["events"] + rest["events"]
    require((rest["cursor"], rest["latest_seq"], rest["has_more"]) == (3, 5, False), "window moved")
    require([json.loads(s) for s in snapshot.read_bytes().splitlines()] == pinned, "window differs from export")
    mismatch = c("check-history", task, snapshot, error="IntegrityError")
    receipt = c("check-history", task, snapshot, "--at", 3)
    require(receipt["sha256"] == exported["sha256"] == sha256(snapshot.read_bytes()).hexdigest(), "wrong history")
    require(len(c("select", task, "sla", "--at", 3)["included"]) == 1, "initial conclusion missing")
    require(len(c("select", task, "sla")["excluded"]) == 1, "counterexample lost")

    c("claim", task, "--rev", 5)
    before = c("audit")
    blocked = c("finish", task, "--rev", 6, "--result", "SLA", "--conclusion", "sla", error="ConflictError")
    require("sla" in blocked, "unexpected cause of rejection")
    require(c("reindex", "--staged")["tasks"] == 1 and c("audit") == before, "failed finish or index changed events")
    require(len(b("select", task, "sla")["excluded"]) == 1, "reindex lost the counterexample")
    step = "Повторить измерение после сверки часов"
    c("save", task, "--rev", 6, "--next", step, "--result", "SLA не подтверждён")
    final = a("show", task)
    states = {row["id"]: row["state"] for row in final["claims"]}
    require(states == {"clock": "contested", "sla": "needs_review"}, "incorrect final evidence")
    require(final["task"]["next_step"] == step and final["task"]["status"] == "open", "handoff back to A")
    require(a("list", "--lease", "available")["tasks"][0]["id"] == task, "missing from queue")
    summary = a("status")
    require(summary["index_ready"] and summary["tasks"]["open"] == 1, "index or release")
    audit = a("audit")
    extra = {}
    if a.versions["package"] == "2.5.0":
        args = ("task-diff", task, "--from", 3, "--to", 7)
        delta = a(*args)
        require(delta == b(*args) == c(*args), "inconsistent historical views")
        require(delta["before"]["head"] == receipt["head"] and delta["after"]["head"] == final["task"]["head"],
                "comparison outside pinned history")
        require({r["id"]: r["after"]["state"] for r in delta["claims"]} == states, "wrong diff")
        require(delta["journal_actions"] == {"claimed": 2, "checkpointed": 2}, "unexpected event")
        require(a("audit") == audit, "comparison changed the journal")
        extra["compared"] = [3, 7]
    require(audit == b("audit") == c("audit") and audit["events"] == summary["events"] == 7, "different journals")
    return dict(clients=[client.versions for client in (a, b, c)], events=audit["events"], states=states,
                pinned=receipt["revision"], stale_claim=stale, unpinned_history=mismatch, blocked=blocked,
                same_anchor=True, staged=True, returned_to_queue=True, **extra)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python", type=Path, nargs=3, help="интерпретаторы трёх venv с установленным пакетом")
    parser.add_argument("--all-orders", action="store_true", help="сделать по одному прогону на каждую перестановку")
    parser.add_argument("--package", choices=("2.4.0", "2.5.0"), default="2.4.0",
                        help="версия всех трёх клиентов; с 2.5.0 проверяется также task-diff")
    args = parser.parse_args()
    runs = []
    for order in permutations(args.python) if args.all_orders else [args.python]:
        with tempfile.TemporaryDirectory() as work:
            clients = [Client(path, actor, Path(work), args.package) for path, actor in zip(order, "ABC", strict=True)]
            runs.append(transfer(*clients))
    print(json.dumps(dict(runs=runs), ensure_ascii=False))
