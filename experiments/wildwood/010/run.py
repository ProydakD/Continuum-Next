"""Перенос локального правила записи на задачу с разделяемым основанием."""
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import tempfile

from continuum_next import IntegrityError, Store, cli
from continuum_next.selection import select_claims


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def usable(report):
    return {entry["id"] for entry in report["included"]}


class Session:
    def __init__(self, path, design, changed, restored):
        path.mkdir()
        author = Store(path / "journal.db", actor="publisher")
        self.key = author.create_task(path.name, "measure", "check", version="v1")["id"]
        author.claim_task(self.key, expected_revision=1)
        entries, targets, self.paths = [], {}, {}
        originals = {}
        for label, src, parents in design:
            material = path / (src+".csv")
            originals[src] = (src + ":before").encode()
            material.write_bytes(originals[src])
            target = "proof."+label
            targets[src] = target
            self.paths[target] = material
            entries.extend([dict(kind="claim", id=label, text=label, requires=parents),
                            dict(kind="evidence", id=target, source=src, text=label, claim=label, stance="supports",
                                 conditions="local", sha256=digest(material))])
        author.checkpoint_task(self.key, "test", "published", expected_revision=2, entries=entries)
        self.store = Store(author.path, actor="witness")
        self.store.claim_task(self.key, expected_revision=3)
        for src in changed:
            material = self.paths[targets[src]]
            material.write_bytes((src + ":after").encode())
            self.check(targets[src], record=True)
            if src in restored:
                material.write_bytes(originals[src])

    def packet(self):
        return self.store.handoff(self.key)

    def check(self, target, record=False):
        args = ["--json", "--actor", self.store.actor, "--db", str(self.store.path), "check-file", self.key,
                target, str(self.paths[target])]
        if record:
            args.extend(["--record", "--conditions", "local", "--rev", str(self.packet()["task"]["revision"])])
        try:
            return cli.execute(cli.parser().parse_args(args))["bytes_match"]
        except IntegrityError:
            if record:
                raise
            return False

    def select(self, goals):
        return usable(self.store.select(self.key, goals, strict=True, conditions="local"))

    def features(self, entry):
        return entry.get("applicability", "reported"), self.check(entry["id"])

    def oracle(self, goals):
        with self.store._tx() as conn:
            task, history = self.store._read(conn, self.key, "lab", None)
        scores = []
        for n in range(len(self.paths)+1):
            for subset in combinations(self.paths, n):
                ledger = deepcopy(history)
                for i, target in enumerate(subset, task["revision"]+1):
                    ledger.publish([dict(kind="verification", target=target, verdict="checked", conditions="local",
                                         reason="replay", sha256=digest(self.paths[target]))], self.store.actor, i)
                packet = ledger.packet(dict(task, revision=task["revision"]+n))
                reached = usable(select_claims(packet, goals, strict=True, conditions="local"))
                scores.append((len(reached), -n, sorted(reached)))
        assert scores[-1][0] == max(scores)[0]
        return max(scores)


def learn(root):
    policy = {}
    for i, (drift, recover) in enumerate(((False, False), (True, True), (True, False))):
        name = f"sample{i}"
        session = Session(root / name, [(name, name, [])], [name] if drift else [], [name] if recover else [])
        item, = session.packet()["evidence"]
        before = session.select([name])
        pair = session.features(item)
        session.check(item["id"], record=True)
        policy[pair] = bool(session.select([name]) - before)
    return policy


def transfer(root, policy, restored):
    design = [("root", "sales", []), ("total", "sales", ["root"]),
              ("join", "other", ["root"]), ("unrelated", "format", [])]
    goals = ["total", "join", "unrelated"]
    session = Session(root, design, ["sales", "other"], restored)
    best, negative_cost, reachable = session.oracle(goals)
    steps = []
    for item in session.packet()["evidence"]:
        if policy[session.features(item)]:
            session.check(item["id"], record=True)
            steps.append(item["claim"])
    actual = session.select(goals)
    return dict(restored=restored, written=steps, achieved=sorted(actual), all_cost=len(design),
                extra=len(steps)+negative_cost, optimal=-negative_cost,
                all_reachable=len(actual) == best and sorted(actual) == reachable,
                independent_intact="unrelated" in actual and "unrelated" not in steps)


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    learned = learn(root)
    cases = [transfer(root / f"held{i}", learned, restored) for i, restored in
             enumerate(([], ["sales"], ["other"], ["sales", "other"]))]
    print(json.dumps(dict(demonstrations=[[*k, v] for k, v in learned.items()], transfer=cases)))
