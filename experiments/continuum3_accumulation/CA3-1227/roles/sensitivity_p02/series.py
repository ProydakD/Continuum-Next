"""Воспроизведение из L после первоначальной регистрации. Один контейнер за раз."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import audit as a

SEALS = {
    "sealed.json":"d7f1de7209ef6487871cf43fd03ec65d211f082b368f0b8bb4b738aaaa8a8bbc",
    "variants.sealed.json":"b937a32c2c10937b38bcd011891a17e7143767e9efda6d9f9dadf9c81783dd44",
    "supplement.sealed.json":"1e49f44bf16af295c94d3ab5663c42c7b6aaf9ba1dfa308d8fa5da5cc14d86f2",
    "explain.sealed.json":"3d7aaf0fde1d6126b0d5fd406c562b90eb9fa363084e15fd36d7e30a074b3760",
    "additional.sealed.json":"062bbd95ea36efd5022dbdb4fdc64f77f3ff6e0dcc9e49e61db5f1fdd0db0a25",
    "RULES.md":"a98b5a08476c2de8e9897ab9095c1d690431b756204c5d80f17ddfc75cd3e4f3",
}


def verify():
    for name,digest in SEALS.items():
        raw = (HERE / name).read_bytes()
        assert a.sha(raw) == digest
        if not name.endswith(".json"):
            continue
        row = json.loads(raw)
        for key in ("files","implementation","code"):
            for fn, h in row.get(key, {}).items():
                assert a.sha((HERE/fn).read_bytes()) == h
        if "registry" in row:
            assert a.sha((HERE/(row["batch"]+".jsonl")).read_bytes()) == row["registry"]


def commands():
    yield ["run.py"]
    for batch in ("variants","supplement"):
        yield ["variants.py","--op","measure","--batch",batch,"--binding",SEALS[batch+".sealed.json"]]
    yield ["explain.py","--binding",SEALS["explain.sealed.json"]]
    yield ["run.py","--sample","--repeat"]
    for batch in ("variants","supplement"):
        yield ["variants.py","--op","repeat","--batch",batch,"--binding",SEALS[batch+".sealed.json"]]
    yield ["extra.py","--binding",SEALS["additional.sealed.json"]]
    yield ["run.py","--repeat"]
    yield ["extra.py","--repeat","--binding",SEALS["additional.sealed.json"]]


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--execute",action="store_true")
    args=parser.parse_args()
    verify()
    for cmd in commands():
        print(*cmd,flush=True)
        if args.execute:
            if cmd==["run.py"] and len(list((HERE/"receipts/pairs").glob("*.json")))==400:
                print("already 400 control observations",flush=True)
                continue
            subprocess.run([sys.executable,"-I","-B","-X","utf8",str(HERE/cmd[0]),*cmd[1:]],check=True)
