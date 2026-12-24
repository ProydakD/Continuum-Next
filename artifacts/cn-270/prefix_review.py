"""Дополнительная локальная сверка P4. Читает закрытый индекс, наружу — только хеши.

python -I -B -X utf8 prefix_review.py CANDIDATE_ROOT PRIVATE_INPUT PUBLIC_RESULT NEW_JSON
"""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

root, private, public, output = (Path(p).resolve() for p in sys.argv[1:])
sys.path.insert(0, str(root))
from continuum_next import Store
from experiments.cn_local_pilot.protocol import digest, registered, inspect_panel, versions
from experiments.cn_local_pilot.replay import choose, prefix
from experiments.cn_local_pilot.scoring import load


class ObservedStore(Store):
    """Наблюдаем данные на входе, не подменяем алгоритм выбора."""
    def recommend(self, task_id, **options):
        policy = options["policy"]
        ids = list(dict.fromkeys(b["task_id"] for b in policy["bindings"]))
        names = {key: f"task.{i}" for i, key in enumerate(ids)}
        packets = []
        for key in ids:
            packet = self.handoff(key)
            task = dict(packet["task"], id=names[key])
            # Случайные ID и время создают разные цепочки аудита этих отдельных БД.
            for field in ("head", "created_at", "updated_at", "lease_until"):
                task.pop(field, None)
            packets.append(dict(packet, task=task))
        normalized_policy = dict(policy, task_id=names[task_id], bindings=[
            dict(row, task_id=names[row["task_id"]]) for row in policy["bindings"]])
        limits = {k: v for k, v in options.items() if k not in ("objective", "direct_confirmation", "policy")}
        self.projection = digest([packets, normalized_policy, limits])
        return super().recommend(task_id, **options)


plan, jobs, manifest = registered(public)
panels, inputs, prep = inspect_panel(private)
assert plan["versions"] == versions() and plan["panels"] == panels
assert all(plan[k] == v for k, v in prep.items())
trials, judges = load(public, jobs, manifest)
assert len(jobs) == len(trials) == len(judges)
pairs = []
for i in range(0, len(jobs), 2):
    a, b = jobs[i:i + 2]
    family, step = a["family"], a["step"]
    assert {a["strategy"], b["strategy"]} == {"S0", "N1"}
    assert (family, step) == (b["family"], b["step"])
    history = [(c.fingerprint, c.expected) for c in inputs[family][:step-1]]
    fingerprints = {}
    for job in (a, b):
        row, judge = trials[job["id"]], judges[job["id"]]
        assert row["prefix"] == prefix(history)
        assert judge["verified"] and judge["measurement"] == digest([
            job["snapshot"], inputs[family][step-1].expected])
        with tempfile.TemporaryDirectory() as temp:
            db = ObservedStore(Path(temp) / "repeat.db", actor="pilot")
            _, reply, _ = choose(db, family, job["count"], history, job["strategy"])
            assert reply["recommended"] == row["selected"] == row["recommended"]
            assert sorted(x["id"] for x in reply["ranked"]) == row["candidates"]
            fingerprints[job["strategy"]] = db.projection
    assert fingerprints["S0"] == fingerprints["N1"]
    pairs.append(dict(family=family, step=step, prefix=digest(prefix(history)), projection=fingerprints))
with output.open("x", encoding="utf-8", newline="\n") as f:
    json.dump(dict(plan=manifest["plan"], pairs=pairs, repeated_choices=len(jobs)), f, indent=2)
    f.write("\n")
print(len(pairs), "equal normalized replays,", len(jobs), "matching choices; sha256", sha256(output.read_bytes()).hexdigest())
