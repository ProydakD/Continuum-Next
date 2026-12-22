"""Воспроизведение ложного отказа и локальное испытание поправки без изменения исходного снимка."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
SNAPSHOT = "51a79f554bb40cd197848f30238fdd341ae8abefe74762507244863d3d223b7e"


def validation(code, patched):
    sys.path.insert(0, str(code))
    from experiments.continuum3_v3 import acceptance
    from experiments.continuum3_v3.codec import digest, load, file_hash, wire
    from experiments.continuum3_v3.e import execute, refund_plan, DSL_VERSION
    from experiments.continuum3_v3.m.adapter import Graph, check_receipt
    from experiments.continuum3_v3.m.trace import _conflict

    def cases(conflict):
        check_receipt(conflict["receipt"])
        args = {"quantity": 5, "price": 40}
        verdicts = {}
        for stage in ("contested", "stale_copy", "restored"):
            snapshot = conflict[stage]
            plan = refund_plan(snapshot, args=args)
            outcome = execute(plan, lambda: snapshot, expected_args=args)
            verdicts[stage] = dict(action=outcome["action"], value=outcome["value"],
                                   requested=outcome["requested"], reason=outcome["reason"])
            if stage == "restored" and patched:
                assert outcome["value"] == 65 and outcome["basis"][0]["ref"]["evidence_ids"] == ["renewed.A"]
                for ids in (["read.A"], [], ["renewed.A", "read.A"], [True], [""]):
                    stale = deepcopy(plan)
                    stale["basis"][0]["ref"]["evidence_ids"] = ids
                    stopped = execute(stale, lambda: snapshot, expected_args=args)
                    assert stopped["action"] == "RECHECK" and not stopped["basis"]
                for ids in ([], [True], [""], ["a", "b"], [" "], [None]):
                    malformed = deepcopy(snapshot)
                    malformed["nodes"]["A"]["ref"]["evidence_ids"] = ids
                    result = execute(refund_plan(malformed, args=args), lambda: malformed)
                    assert result["action"] == "RECHECK"
        assert verdicts["contested"]["requested"] == ["A"]
        assert verdicts["stale_copy"]["requested"] == (["C"] if patched else ["A"])
        assert verdicts["restored"]["action"] == ("ANSWER" if patched else "RECHECK")
        return verdicts

    data = load(BASE / "checks/acceptance.json.gz")["data"]
    saved = cases(data["graph"]["conflict"])
    with tempfile.TemporaryDirectory() as tmp:
        graph = Graph(Path(tmp))
        graph.seed()
        fresh = cases(_conflict(graph))
        assert saved == fresh
        latest = graph.snapshot()
        result = execute(refund_plan(latest, args={"quantity": 5, "price": 40}), graph.snapshot)
        assert result["value"] == (65 if patched else None)
    tests = acceptance.interpreter(data["graph"])
    comparisons = {}
    for split in ("open", "selection"):
        rows = []
        for i in range(8):
            path = BASE / split / "records" / f"reader-{i:02}.json.gz"
            record = load(path)
            checksum = record.pop("checksum")
            assert digest(record) == checksum
            sample = record["data"]
            check_receipt(sample["receipt"], anchor=sample["snapshot"]["anchor"])
            for arm in ("R2", "R3", "R4"):
                before = sample["arms"][arm]
                original = before["plan"]
                current = refund_plan(sample["snapshot"], ids=original["ids"], args=original["args"])
                assert wire(current) == wire(dict(original, dsl=DSL_VERSION))
                replay = execute(current, lambda: sample["snapshot"], expected_args=original["args"])
                assert wire(replay) == wire(before["action"])
                rows.append(dict(index=i, arm=arm, reader_sha256=file_hash(path),
                                 action=digest(replay), value=replay["value"]))
        comparisons[split] = rows
    return dict(dsl=DSL_VERSION, executor=file_hash(code/"experiments/continuum3_v3/e/executor.py"),
                fresh=fresh, saved=saved, replay=comparisons, finite=sum(v["total"] for v in tests["counts"].values()),
                controls=len(tests["controls"]), malformed_and_stale=11 if patched else 0)


def main():
    if len(sys.argv) > 1:
        print(json.dumps(validation(Path(sys.argv[1]), sys.argv[2] == "patched")))
        return
    archive = BASE / "source.zip"
    assert sha256(archive.read_bytes()).hexdigest() == SNAPSHOT
    patch = HERE / "evidence.patch"
    result = dict(source=SNAPSHOT, patch=sha256(patch.read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as source:
            source.extractall(tmp)
        for label in ("original", "patched"):
            if label == "patched":
                subprocess.run(["git", "apply", "--check", str(patch)], check=True, cwd=tmp)
                subprocess.run(["git", "apply", str(patch)], check=True, cwd=tmp)
            out = subprocess.check_output([sys.executable, "-I", "-S", "-B", "-X", "utf8", str(__file__),
                                           tmp, label], cwd=tmp)
            result[label] = json.loads(out)
        assert result["original"]["replay"] == result["patched"]["replay"]
        test = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "unittest", "-q",
                               "experiments.continuum3_v3.e.test_executor"], cwd=tmp,
                              capture_output=True, check=True)
        assert b"Ran 12 tests" in test.stderr and b"OK" in test.stderr
        result["tests"] = 12
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
