"""Дифференциальная проверка прежнего API 2.6.1 → 2.7.0. Только синтетика."""
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SEED = 261270


def worker(archive):
    sys.path.insert(0, str(ROOT / archive))
    from continuum_next import __version__, __file__
    from continuum_next.ledger import Ledger, canonical
    from continuum_next.planning import recommend
    assert archive in __file__
    rng = Random(SEED)
    explicit = __version__ == "2.7.0"
    hashes = []
    for i in range(160):
        hypotheses = [f"h{n}" for n in range(rng.randrange(2, 8))]
        items = [dict(kind="claim", id=h, text=h) for h in hypotheses]
        fields = {}
        for j in range(1, rng.randrange(3, 10)):
            key = f"plan{j}"
            # Есть повторные имена, прежние условия и заведомо неразличающие исходы.
            selected = rng.sample(hypotheses, rng.randint(2, len(hypotheses)))
            shift = rng.randrange(5)
            fields[key] = dict(text="method" + str(j % 3), hypotheses=selected,
                               version="A" if j == 1 or shift != 2 else "B",
                               conditions="east" if j == 1 or shift != 1 else "west",
                               seconds=rng.randint(1, 25), cost=rng.randint(0, 4))
            cut = rng.randrange(len(selected) + 1)
            outcomes = [dict(id="yes", excludes=selected[:cut]), dict(id="no", excludes=selected[cut:])]
            if i % 11 == 0:
                outcomes[1]["excludes"] = []
            items.append(dict(kind="experiment", id=key, outcomes=outcomes, risk=rng.randrange(6), **fields[key]))
        book = Ledger()
        book.publish(items, "tester", 2)
        entries = [dict(kind="attempt", id="failed", experiment="plan1", status="failed", source="meter",
                        result="timeout", retry_when="changed", **fields["plan1"])]
        for j in range(i % 5):
            key = rng.choice(list(fields))
            status = rng.choice(("failed", "inconclusive", "observed"))
            entries.append(dict(kind="attempt", id="a" + str(j), experiment=key, status=status,
                                source=f"source{j}", result="measurement", retry_when="new iteration", **fields[key]))
            if status == "observed":
                entries[-1]["outcome"] = rng.choice(("yes", "no"))
        if i % 7 == 1:
            entries.append(dict(kind="withdraw", target="plan2", reason="superseded"))
        book.publish(entries, "tester", 3)
        packet = book.packet(dict(id=f"task{i}", version="A", workspace="lab", revision=3, head=str(i)))
        unchanged = canonical(packet)
        for objective in ("score", "one_probe"):
            for compare in (False, True):
                for retry in (None, ["failed"]):
                    options = dict(conditions="east", version="A", compare_history=compare, objective=objective,
                                   retry_failed=retry, strict=i % 2 == 0, max_cost=i % 5, max_seconds=5 + i % 22,
                                   max_risk=i % 6)
                    res = recommend(packet, **options)
                    if explicit:
                        assert res == recommend(packet, **options, direct_confirmation=False, policy=None, history=None,
                                                snapshot=None, offset=0)
                    assert unchanged == canonical(packet)
                    hashes.append(sha256(canonical(res).encode()).hexdigest())
    print(json.dumps(dict(version=__version__, snapshots=i + 1, hashes=hashes)))


def compare():
    controls = []
    for archive in ("BASELINE.zip", "MODIFIED_FILE.zip"):
        blob = subprocess.check_output([sys.executable, "-I", "-B", "-X", "utf8", __file__, archive], timeout=120)
        controls.append(json.loads(blob))
    old, new = controls
    assert old["version"] == "2.6.1" and new["version"] == "2.7.0"
    differences = [i for i, (a, b) in enumerate(zip(old["hashes"], new["hashes"], strict=True)) if a != b]
    print(json.dumps(dict(seed=SEED, snapshots=new["snapshots"], comparisons=len(new["hashes"]),
                          differences=differences, versions=[old["version"], new["version"]],
                          digests=[sha256("".join(c["hashes"]).encode()).hexdigest() for c in controls])))
    if differences:
        raise SystemExit(2)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(sys.argv[1])
    else:
        compare()
