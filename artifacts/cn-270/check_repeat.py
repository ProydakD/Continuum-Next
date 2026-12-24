"""Validate outputs of RESUME.md (Windows, same Python, Node and local fixture).
No model calls, no private inputs. Reports durations separately from exact agreement.
"""
from hashlib import file_digest, sha256
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def canonical(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def rows(folder, name):
    file = folder / (name + ".jsonl")
    compressed = folder / (name + ".jsonl.gz")
    assert file.exists() != compressed.exists()
    with (file.open("rb") if file.exists() else gzip.open(compressed, "rb")) as stream:
        yield from map(json.loads, stream)


def decisions(folder):
    for trial, judge in zip(rows(folder, "trials"), rows(folder, "judge"), strict=True):
        assert trial["id"] == judge["id"]
        assert sha256(canonical(trial)).hexdigest() == judge.pop("trial_hash")
        for field in ("elapsed_ns", "read_ns", "setup_ns", "tool_ns", "update_ns"):
            trial.pop(field)
        for call in trial["calls"]:
            call.pop("planner_ns")
            call.pop("tool_ns")
        yield canonical([trial, judge])


def p3(original, repeat):
    assert checksum(original / "plan.json") == checksum(repeat / "plan.json")
    first = read(original / "manifest.json")
    second = read(repeat / "manifest.json")
    for record in (first, second):
        record.pop("prepare_ns")
    assert first == second
    for name in ("inputs", "assignments"):
        assert checksum(repeat / f"{name}.jsonl") == second[name + "_hash"]
    for name in ("trials", "judge"):
        assert checksum(repeat / f"{name}.jsonl") == read(repeat / "complete.json")[name + "_hash"]
    n, combined = 0, sha256()
    for before, after in zip(decisions(original), decisions(repeat), strict=True):
        assert before == after, n
        n += 1
        combined.update(before + b"\n")
    stats = read(repeat / "metrics.json")
    assert stats["assignments"] == n
    horizon = str(stats["steps"])
    arm = stats["histories"]["own"]["horizons"][horizon]
    comparison = arm["comparisons"]["N1/S0"]
    prior = read(original / "metrics.json")["histories"]["own"]["horizons"][horizon]["comparisons"]["N1/S0"]
    for field in ("wins", "losses", "missing_pairs", "solved_pp", "solved", "correct"):
        assert comparison[field] == prior[field]
    return dict(plan=first["plan_hash"], identical=n, normalized_sha=combined.hexdigest(),
                second_receipt=read(repeat / "complete.json"),
                repeated_own_ms={key: row["time"]["cumulative_ns"] / 1e6 for key, row in arm["arms"].items()},
                repeated_own_saving=comparison["saving_pct"]["elapsed_ns"],
                repeated_own_payback=comparison["payback"]["elapsed_ns"])


def p4(repeat):
    original = HERE / "auctiongate"
    for filename in ("assignments.json", "manifest.json", "plan.json"):
        assert checksum(original / filename) == checksum(repeat / filename)
    for name, volatile in [("trials", {"elapsed_ns", "timing_ns", "planner_snapshot"}), ("judges", {"trial"})]:
        n = 0
        for before, after in zip(rows(original, name), rows(repeat, name), strict=True):
            assert before.keys() == after.keys()
            assert all(before[k] == after[k] for k in before.keys() - volatile)
            n += 1
        assert n == 32
    metrics = read(repeat / "metrics.json")
    review = read(original / "metrics.json")
    assert metrics["pairs"] == review["pairs"]
    outcomes = {}
    for key, arm in metrics["strategies"].items():
        outcomes[key] = {field: arm[field] for field in ("assigned", "agreed", "missed_defects")}
        assert all(review["strategies"][key][k] == v for k, v in outcomes[key].items())
    return dict(identical=n, pairs=metrics["pairs"], repeated_counts=outcomes,
                repeated_ms_per_match={k: s["with_preparation_ns_per_success"] / 1e6
                                       for k, s in metrics["strategies"].items()})


def verify(work):
    versions = {}
    for key, version in (("base260", "2.6.0"), ("fix261", "2.6.1"),
                         ("candidate270", "2.7.0"), ("from-wheel", "2.7.0")):
        audit = read(work / (key + ".json"))
        expected = ["names_case", "env_case", "basis_case", "mixed_types", "chain"] if key == "base260" else []
        assert audit["version"] == version and audit["differences"] == expected and not audit["skipped"]
        versions[key] = dict(version=audit["version"], differences=expected, skipped=[])
    d1 = read(work / "d1/repeat01.json")
    for field in ("plan", "driver", "snapshot", "wheel", "suites"):
        assert d1[field] == read(HERE / "d1/evidence.json")[field]
    assert len(d1["checks"]) == 321 and all(r["ok"] for r in d1["checks"])
    assert checksum(HERE / "auctiongate/normalized-review.json") == checksum(work / "prefix.json")
    for name in ("REPORT.md", "metrics.json"):
        assert checksum(HERE / "sessions" / name) == checksum(work / "review-sessions" / name)
    return dict(versions=versions, d1=len(d1["checks"]), d1_receipt=checksum(work / "d1/repeat01.json"),
                no_new_reader_sessions=True,
                development=p3(HERE / "development/trials", work / "development-public"),
                holdout=p3(HERE / "trials", work / "holdout-public"), p4=p4(work / "p4"),
                p5="identical metrics and report")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    print(json.dumps(verify(Path(sys.argv[1])), indent=2, sort_keys=True))
