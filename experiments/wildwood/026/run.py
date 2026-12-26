import json
import subprocess


def example(name):
    return json.loads(subprocess.check_output(["git", "show", "e80a19d:examples/" + name + ".json"]))

from collections import Counter
from itertools import permutations
from pathlib import Path
import tempfile

from continuum_next.demo import scenario
from continuum_next.ledger import Ledger


def traces(claims, observations):
    signatures = []
    for item in observations:
        trials = []
        for sample in ([item], [r for r in observations if r != item]):
            ledger = Ledger()
            ledger.publish(claims + sample, "reader", 2)
            result = ledger.packet(dict(workspace="lab", id="read", revision=2, head="here"))
            trials.append(sorted(c["state"] for c in result["claims"]))
        signatures.append(trials)
    return signatures


def compare(left, right, twin):
    claims = [r for r in left if r["kind"] == "claim"]
    original = [r for r in left if r["kind"] == "evidence"]
    renamed = [dict(kind="claim", id="goal" + str(i), text=r["text"],
                    requires=["goal0"] if r["requires"] else []) for i, r in enumerate(right["claims"])]
    names = {r["id"]: "goal" + str(i) for i, r in enumerate(right["claims"])}
    translated = {r["id"]: r for r in right["evidence"]}
    other = [dict(kind="evidence", id="record" + str(i), text=r["text"], claim=names[r["claim"]],
                  source="row" + str(i), stance=r["stance"])
             for i, r in enumerate(translated[e["id"]] for e in original)]
    if twin:
        original.append(dict(original[0], id="echo", source="echo"))
        other.append(dict(other[0], id="copy", source="copy"))
    target = traces(claims, original)
    stats = Counter()
    for order in permutations(range(len(other))):
        rows = [other[i] for i in order]
        guesses = traces(renamed, rows)
        for pos, index in enumerate(order):
            stats["items"] += 1
            stats["position_errors"] += pos != index
            for key, features, sought in [
                ("trace", target, guesses[pos]),
                ("stance", [e["stance"] for e in original], rows[pos]["stance"]),
                ("text", [e["text"] for e in original], rows[pos]["text"]),
            ]:
                found = [i for i, x in enumerate(features) if x == sought]
                stats[key + "_abstain"] += len(found) != 1
                stats[key + "_wrong"] += len(found) == 1 and found[0] != index
    return stats


with tempfile.TemporaryDirectory() as work:
    initial = example("initial") + example("challenge")
    other = scenario(Path(work) / "demo.db")
    print(json.dumps({tag: compare(initial, other, twin) for tag, twin in [("plain", False), ("duplicate", True)]}))
