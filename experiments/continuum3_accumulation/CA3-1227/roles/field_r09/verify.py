"""Проверка связей закрытой записи и вычисление обезличенных исходов без Docker."""
from collections import Counter
from datetime import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle import IMAGE, LIMITS, freeze
from dispatch import arguments
from field import HERE, OUT, encode, ledger, read, rows, save, sha

EXPECTED = {"positive": "++++", "instances": "-+++", "semantic": "-+-+", "message_gate": "-+--"}


def evidence():
    core = read(HERE / "native.json")
    history = read(HERE / "history.json")
    assert core["evidence_sha256"] == sha((OUT / "native-evidence.jsonl").read_bytes())
    assert history["dispositions_sha256"] == sha((OUT / "source-dispositions.jsonl").read_bytes())
    assert history["event_sha256"] == sha((OUT / "event-check.jsonl").read_bytes())
    assert history["strict"] == core["cases"] == core["blocked_both"]
    assert sum(core["unique_witness"].values()) == core["unique_revisions"]
    assert len(list(rows(HERE / "native-dispositions.jsonl"))) == history["strict"]


def verify(directory, protocol):
    before = read(directory / "before.json")
    after = read(directory / "after.json")
    assert before["image"] == IMAGE and before["system"] == "linux" and before["cpu"] == "amd64"
    assert before["frozen"] == sha((HERE / "frozen.json").read_bytes())
    assert before["payload"] == protocol["payload"] and before["limits"] == LIMITS
    assert before["args"] == sha(encode(arguments(before["image_id"], before["payload"])))
    assert after["before"] == sha((directory / "before.json").read_bytes())
    elapsed = datetime.fromisoformat(after["ended"]) - datetime.fromisoformat(before["started"])
    assert elapsed.total_seconds() > 0
    assert after["stdout"] == sha((directory / "events.jsonl").read_bytes())
    observed = list(rows(directory / "events.jsonl"))
    summary = dict(attempt=directory.name, started=before["started"], ended=after["ended"],
                   elapsed_ms=round(elapsed.total_seconds() * 1000), image_id=before["image_id"],
                   frozen=before["frozen"], before=after["before"], events=after["stdout"],
                   after=sha((directory / "after.json").read_bytes()), rows=len(observed), code=after["code"])
    if after["code"] or not observed:
        return dict(**summary, status="infra"), []
    first = observed[0]
    assert first["mode"] == "control" and first["payload"] == protocol["payload"]
    if first["outcome"]["stage"] != "environment_ok":
        return dict(**summary, status="control_failed"), []
    assert first["outcome"]["no_pandas"] and first["outcome"]["python"] == "3.12.0"
    assert first["outcome"]["versions"] == {"numpy": "1.26.1", "dateutil": "2.8.2",
        "pytz": "2023.3.post1", "tzdata": "2023.3", "six": "1.16.0"}
    summary.update(control=first["outcome"], expanded=first["expanded"])
    expected = [(c["case"], c["mode"], variant, repeat)
                for c in protocol["cases"] for variant in c["variants"] for repeat in range(1, 4)]
    actual = [(r["case"], r["mode"], r["variant"], r["repeat"]) for r in observed[1:]]
    assert expected == actual
    stages = {"package": Counter(), "module": Counter()}
    receipts = []
    grouped = {}
    for item in observed[1:]:
        case = item["case"]
        mode = item["mode"]
        name = item["variant"]
        result = item["outcome"]
        stage = result["stage"]
        stages[mode][stage] += 1
        grouped.setdefault((case, name), set()).add(sha(encode(result)))
        row = dict(attempt=directory.name, case=case, mode=mode, variant=name, repeat=item["repeat"],
                   stage=stage, receipt=sha(encode(item)), result=sha(encode(result)))
        if stage == "blocked_own_extension":
            assert mode == "package"
            assert any(r["exception"] == "ModuleNotFoundError" and r["missing"] == "pandas._libs.pandas_parser"
                       and ["pandas/_libs/__init__.py", 16] in r["frames"] for r in result["errors"])
        if stage == "measured":
            meta = read(OUT / "cases" / case / "meta.json")
            assert result["source_sha256"] == meta["variants"][name]
            assert all(type(v) is bool for v in result["checks"].values())
            row.update(checks=result["checks"])
        receipts.append(row)
    summary.update(stages=stages, stable_groups=sum(len(v) == 1 for v in grouped.values()),
                   groups=len(grouped), status="technical_only")
    vectors = {}
    if stages["module"]["measured"] == 12:
        for key in EXPECTED:
            vectors[key] = ["".join("+" if r["checks"][key] else "-" for r in receipts
                                     if r["mode"] == "module" and r["repeat"] == n) for n in range(1, 4)]
    summary.update(module_vectors=vectors, expected=EXPECTED,
                   matched=all(vectors.get(k) == [v] * 3 for k, v in EXPECTED.items()))
    return summary, receipts


def main():
    evidence()
    assert (HERE / "frozen.json").is_file()
    _, protocol = freeze()
    runs = sorted(p for p in (OUT / "runs").iterdir() if p.is_dir())
    assert runs
    baseline = None
    for i, folder in enumerate(runs, 1):
        assert folder.name == f"a{i:03}"
        report, records = verify(folder, protocol)
        if baseline is not None:
            assert report["image_id"] == baseline
        baseline = report["image_id"]
        save(HERE / (folder.name + ".json"), report)
        ledger(HERE / (folder.name + "-receipts.jsonl"), records)
        print(encode(report).decode())


if __name__ == "__main__":
    main()
