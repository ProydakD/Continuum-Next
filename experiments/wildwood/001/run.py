"""Обучение на наблюдаемых переходах, без чтения текста ошибок."""
from collections import Counter, defaultdict
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from itertools import product
import json
from pathlib import Path
import tempfile

from continuum_next import Store, cli


def demonstrations(root, transfer):
    alice, bob = ("Kira", "Lev") if transfer else ("A", "B")
    actions = {"claim": [], "renew": [], "save": ["--next", "x", "--result", "y"],
               "finish": ["--result", "z"]}
    path = root / "state.db"
    actor = Store(path, actor=alice)
    visitor = Store(path, actor=bob)
    for depth, name, cmd, gap in product(range(3), (alice, bob), actions, (0, -1 if transfer else 1)):
        row = actor.create_task("Y" if transfer else "X", "check", "go")
        key = row["id"]
        if transfer:
            visitor.claim_task(key, expected_revision=row["revision"])
            row = visitor.checkpoint_task(key, "go", "done", expected_revision=2)
        if depth:
            row = actor.claim_task(key, expected_revision=row["revision"])
        if depth == 2:
            row = actor.finish_task(key, "end", expected_revision=row["revision"])
        revision = row["revision"]
        args = ["--json", "--db", str(path), "--actor", name, cmd, key,
                "--rev", str(revision + gap), *actions[cmd]]
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            code = cli.main(args)
        delta = actor.handoff(key)["task"]["revision"] - revision
        owner = row["lease_owner"]
        yield (cmd, row["status"], owner is None, owner == name, gap == 0), (code, delta)


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    table, baseline = defaultdict(Counter), defaultdict(Counter)
    for features, outcome in demonstrations(root, False):
        table[features][outcome] += 1
        baseline[features[0]][outcome] += 1
    scores = Counter()
    for features, actual in demonstrations(root, True):
        scores["held_out"] += 1
        scores["accepted"] += actual[0] == 0
        for model, distribution in (("gestures", table[features]), ("command", baseline[features[0]])):
            guess = distribution.most_common(1)[0][0] if distribution else None
            scores[model + "_exact"] += guess == actual
            scores[model + "_false_allow"] += guess is not None and guess[0] == 0 and actual[0] != 0
    print(json.dumps(dict(scores=scores, states=len(table), ambiguous=sum(len(v) > 1 for v in table.values()))))
