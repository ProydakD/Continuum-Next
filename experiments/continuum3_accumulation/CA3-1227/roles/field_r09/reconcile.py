"""Исправление формата чтения квитанции, не приёмки. После запуска a001.
В frozen.json публичный ключ label, в execution-plan.json и событиях ключ case.
Не меняет исходный проверяющий, заморозку, входной поток, проверки или данные.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle import freeze
from field import HERE, OUT, encode, ledger, read, rows, save, sha
from verify import evidence, verify


def normalized(protocol):
    plan = read(OUT / "execution-plan.json")
    assert protocol["plan"] == sha((OUT / "execution-plan.json").read_bytes())
    cases = []
    for public, private in zip(protocol["cases"], plan["cases"], strict=True):
        assert public["label"] == private["case"] and "case" not in public
        assert public["mode"] == private["mode"]
        assert public["files"] == len(private["visible"])
        assert public["repeats"] == 3
        assert public["variants"] == [v for v in ("before", "reference", "wrong", "alternative")
                                      if v in private["variants"]]
        cases.append(dict(public, case=public["label"]))
    assert len({c["case"] for c in cases}) == len(cases)
    return dict(protocol, cases=cases)


def main():
    evidence()
    assert (HERE / "frozen.json").is_file()
    _, frozen = freeze()
    protocol = normalized(frozen)
    assert frozen == read(HERE / "frozen.json")
    runs = sorted(p for p in (OUT / "runs").iterdir() if p.is_dir())
    assert runs
    baseline = None
    for i, folder in enumerate(runs, 1):
        assert folder.name == f"a{i:03}"
        report, records = verify(folder, protocol)
        if baseline is not None:
            assert report["image_id"] == baseline
        baseline = report["image_id"]
        outcomes = list(rows(folder / "events.jsonl"))
        if report["status"] == "technical_only":
            assert len(outcomes) == len(records) + 1
            for source, record in zip(outcomes[1:], records, strict=True):
                assert record["receipt"] == sha(encode(source))
                assert record["result"] == sha(encode(source["outcome"]))
                assert all(record[k] == source[k] for k in ("case", "mode", "repeat", "variant"))
        report["reader"] = dict(original_sha256=frozen["files"]["verify.py"], adapter=sha(Path(__file__).read_bytes()),
                                adjustment="frozen.cases[].label == plan.cases[].case")
        save(HERE / (folder.name + ".json"), report)
        ledger(HERE / (folder.name + "-receipts.jsonl"), records)
        print(encode(report).decode())


if __name__ == "__main__":
    main()
