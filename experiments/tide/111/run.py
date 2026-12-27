from contextlib import contextmanager
import json
from pathlib import Path
import tempfile

from continuum_next import cli


@contextmanager
def session(name):
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "demo.sqlite3"
        parser = cli.parser()

        def run(*args):
            return cli.execute(parser.parse_args(["--db", str(db), "--json", *map(str, args)]))

        packet = cli.execute(parser.parse_args(["--json", "demo", "--scenario", name, "--save-as", str(db)]))
        yield packet, run


def states(packet):
    return {c["id"]: c["state"] for c in packet["claims"]}


def history(packet, run):
    task = packet["task"]
    return {r: run("show", task["id"], "--at", r) for r in range(1, task["revision"] + 1)}


if __name__ == "__main__":
    template = next(line.split()[2:] for line in Path("README.md").read_text("utf8").splitlines()
                    if line.startswith("python @cli task-diff "))
    expected = [int(template[3]), int(template[5])]
    consistent = {"first", "last"}
    results = []
    for name in ("export", "export", "clock"):
        with session(name) as (packet, run):
            timeline = history(packet, run)
            matches = [r for r, snapshot in timeline.items() if states(snapshot) == packet["before"]]
            bounds = {"first": min(matches), "last": max(matches)}
            if name == "export":
                consistent &= {k for k, r in bounds.items() if r == expected[0]}
            pair = [bounds["last"], max(timeline)]
            diff = run(template[0], packet["task"]["id"], template[2], pair[0], template[4], pair[1])
            results.append(dict(name=name, matches=matches, interval=pair, fields=sorted(diff)))
    print(json.dumps(dict(fixed=expected, rules=sorted(consistent), sessions=results)))
