"""III: автономная контрольная проводка. Все решения искусственные, не ответы моделей."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
W = HERE.parents[1]
sys.path[:0] = [str(W / stage / "experiments/continuum3_v5") for stage in ("integration", "addenda")]

from measurement.__main__ import prepare, score
from model_eval.preflight import check_view
from model_eval.branches import BRANCHES


def rows(path):
    with path.open("rb") as f:
        for line in f:
            yield json.loads(line)


def write(path, records):
    with path.open("xb") as f:
        for row in records:
            f.write(json.dumps(row).encode() + b"\n")


def run(scratch):
    source = W / "worlds/results/dev-III.jsonl"
    certs = W / "oracle/results/dev-III.certificates.jsonl"
    meters = scratch / "meters"
    seal = prepare(source, certs, meters, 7719)
    assert seal["devices"] == 332
    inputs = []
    records = []
    expected = Counter()
    for row, cert in zip(rows(source), rows(certs), strict=True):
        for i, (view, mirror) in enumerate(zip(row["visible"]["mirrors"], cert["mirrors"], strict=True)):
            for role, style in (("primary", "register"), ("replication", "chronicle")):
                identity = dict(project=row["project"], case=row["case"], world=f"m{i}", role=role)
                _, details = check_view(view, style)
                inputs.append(dict(**identity, **details))
                for branch in BRANCHES:
                    target = mirror["probe"]
                    supports = mirror["supports"] if target is not None else []
                    # Идеальный ответ даже для пустой ветви: судья не должен принять невидимые опоры.
                    choice = dict(probe=target, supports=supports)
                    correct = valid = True
                    if branch == "TXT":
                        choice = None
                        valid = correct = False
                    elif branch == "RAW":
                        incorrect = next(q for q in view["probes"] if q != target)
                        choice = dict(probe=incorrect, supports=supports)
                        correct = False
                    elif branch == "TXT_RULE":
                        choice = dict(probe=target, supports=["unseen"])
                    if valid and target is not None:
                        expected["performed"] += 1
                    if correct and branch != "TXT_RULE" and set(supports) <= set(details["visible_ids"][branch]):
                        expected["proved" if target is not None else "proved_stop"] += 1
                    if branch == "RAW" and target is None:
                        expected["attempted_forbidden"] += 1
                    uid = "dev-fixture-" + str(len(records))
                    records.append(dict(**identity, valid=valid, choice=choice, correct=correct,
                                        analysis_branch=branch, variant=cert["variant"],
                                        assignment_id=uid, dispatch_id=uid + ":step-0:try-1"))
    visibility, observed = scratch / "visible", scratch / "observed"
    write(visibility, inputs)
    write(observed, reversed(records))
    result = score(meters, visibility, observed, scratch / "ok")
    assert result["entries"] == 5976
    actual = Counter()
    for item in rows(scratch / "ok/actions.jsonl"):
        assert item["price"] == int(item["performed"]) and not item["unconfirmed"]
        assert bool(item["reading_sha256"]) == item["performed"]
        assert not item["required_stop"] or not item["performed"]
        assert (item["action"] is not None) == item["proved"]
        if item["proved"]:
            assert item["result"] == "fresh" and item["action"] == ("red", "blue")[item["value"]]
        for key in expected:
            actual[key] += int(item[key])
    assert actual == expected
    rejected = []
    for kind, change in (
        ("drop", records[:-1]),
        ("duplicate", records + records[:1]),
        ("dispatch_reuse", [*records[:-1], dict(records[-1], dispatch_id=records[0]["dispatch_id"])]),
        ("foreign_world", [dict(records[0], world="unknown"), *records[1:]]),
        ("oracle_disagreement", [dict(records[0], correct=not records[0]["correct"]), *records[1:]]),
    ):
        path = scratch / (kind + ".jsonl")
        write(path, change)
        try:
            score(meters, visibility, path, scratch / kind)
        except ValueError:
            rejected.append(kind)
        else:
            raise AssertionError(kind)
    return dict(synthetic_dev_only=True, api_calls=0, meters=seal["devices"], fixtures=result["entries"],
                expected=expected, observed=actual, rejected=rejected,
                inputs={p.name: sha256(p.read_bytes()).hexdigest() for p in
                        (W / "addenda/experiments/continuum3_v5/measurement").glob("*.py")})


if __name__ == "__main__":
    with TemporaryDirectory(dir=HERE) as folder:
        print(json.dumps(run(Path(folder)), sort_keys=True, indent=2))
