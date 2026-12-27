"""Проверка индексного алгоритма независимым перебором пар."""
from itertools import combinations
import json
from pathlib import Path

from experiments.tide.reversals import reversals


def read(n):
    path = Path(__file__).resolve().parents[1] / str(n) / "result.json"
    return json.loads(path.read_text(encoding="utf-8"))


def brute(rows):
    edges = []
    for a, b in combinations(rows, 2):
        if a["session"] != b["session"] or a["outcome"] == b["outcome"]:
            continue
        diff = [k for k in a["factors"] if a["factors"][k] != b["factors"][k]]
        if len(diff) == 1:
            k, = diff
            edges.append((k, a["factors"][k] == a["outcome"], a["session"]))
    return sorted({k for (k, sign, s), (j, other, t) in combinations(edges, 2)
                   if k == j and sign != other and s != t})


def single():
    return [dict(session="watch-on" if r["watch"] else "watch-off",
                 factors={k: v for k, v in r.items() if k != "action"}, outcome=r["action"] == "use")
            for r in read(121)["rows"]]


def main():
    first = single()
    names = ("watch_a", "complete_a", "watch_b", "complete_b", "moved")
    chain = [dict(session="version-" + k[-1], outcome=bool(y),
                  factors={name: bit == "1" for name, bit in zip(names, k)})
             for k, y in read(124)["actual"].items()]
    checks = {}
    for key, rows in (("single", first), ("chain", chain)):
        cards = reversals(rows)
        checks[key] = [c["factor"] for c in cards]
        assert checks[key] == brute(rows)
        assert reversals(rows[::-1]) == cards
        assert not reversals([dict(r, session=str(i)) for i, r in enumerate(rows)])
        try:
            reversals(rows + [dict(rows[0], outcome=not rows[0]["outcome"])])
        except ValueError as exc:
            assert "conflicting" in str(exc)
        else:
            raise AssertionError("contradiction accepted")
    card, = reversals(first)
    old = read(122)["selected"]["complete"]
    for key, action in [("gain", "use"), ("loss", "recheck")]:
        assert [dict(r["factors"], action="use" if r["outcome"] else "recheck")
                for r in card[key]] == old[action]
    return dict(matched=checks, isolated_cards=0, contradictions_refused=2, same_as_122=True)


if __name__ == "__main__":
    print(json.dumps(main()))
