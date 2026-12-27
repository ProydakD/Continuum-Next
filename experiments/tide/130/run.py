"""Проверки двух способов ввода и всех распределений двумерных таблиц."""
from importlib import import_module
from itertools import product
import json
import subprocess
import sys

from experiments.tide.reversals import reversals

lab = import_module("experiments.tide.127.run")


def cli(payload=None, *, valid=True):
    option = "--demo" if payload is None else "--stdin"
    p = subprocess.run([sys.executable, "-B", "-m", "experiments.tide", option],
                       capture_output=True, input=payload)
    if not valid:
        assert p.returncode == 2 and not p.stdout and b"error:" in p.stderr, p
        return
    assert p.returncode == 0 and not p.stderr, p
    report = json.loads(p.stdout)
    assert report["scope"] == "observed_only"
    return report["cards"]


def check_tables():
    points = list(product([False, True], repeat=2))
    examined = issued = 0
    for outcomes in product([False, True], repeat=4):
        for owners in product(["", "a", "b", "ab"], repeat=4):
            rows = [dict(session=s, factors=dict(x=x, y=y), outcome=v)
                    for (x, y), v, group in zip(points, outcomes, owners) for s in group]
            if not rows:
                continue
            result = reversals(rows)
            assert [c["factor"] for c in result] == lab.brute(rows)
            assert reversals(rows[::-1] + rows) == result
            for card in result:
                assert card["gain"][0]["session"] != card["loss"][0]["session"]
                for key in ["gain", "loss"]:
                    a, b = card[key]
                    assert a in rows and b in rows and a["session"] == b["session"]
                    assert not a["factors"][card["factor"]] and b["factors"][card["factor"]]
                    assert a["factors"] | {card["factor"]: True} == b["factors"]
                    assert a["outcome"] != b["outcome"] == (key == "gain")
            examined += 1
            issued += bool(result)
    return dict(examined=examined, with_cards=issued)


def encode(rows):
    return json.dumps(rows).encode()


def main():
    demo = cli()
    assert demo == reversals(lab.single())
    alternate = lab.read(129)
    assert cli(encode(alternate["rows"])) == alternate["cards"]
    alone = [dict(row, session=str(i)) for i, row in enumerate(lab.single())]
    assert cli(encode(alone)) == []
    r = alone[0]
    bad = [b'[{"session":"a","session":"b"}]', encode([r, dict(r, outcome=not r["outcome"])]),
           encode([r, dict(r, factors={"watch": True})]),
           encode([dict(r, factors=r["factors"] | {"watch": 1})])]
    for blob in bad:
        cli(blob, valid=False)
    return dict(demo=demo[0]["factor"], alternate=alternate["cards"][0]["factor"],
                separated=0, rejected=len(bad), exhaustive=check_tables())


if __name__ == "__main__":
    print(json.dumps(main()))
