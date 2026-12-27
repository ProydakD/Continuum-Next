"""Исчерпывающий контроль для малого числа строк."""
from itertools import combinations
import json
from pathlib import Path


def flips(rows):
    edges = {}
    for a, b in combinations(rows, 2):
        if a["action"] == b["action"]:
            continue
        diff = [k for k in a if k != "action" and a[k] != b[k]]
        if len(diff) == 1:
            key, = diff
            low, high = (b, a) if a[key] else (a, b)
            edges.setdefault(key, {})[high["action"]] = [low, high]
    return {k: v for k, v in edges.items() if len(v) == 2}


def main():
    source = Path(__file__).resolve().parents[1] / "121/result.json"
    rows = json.loads(source.read_text("utf-8"))["rows"]
    counts = dict(all=0, balanced=0, found=0)
    for packet in combinations(rows, 4):
        counts["all"] += 1
        counts["balanced"] += sum(row["action"] == "use" for row in packet) == 2
        counts["found"] += bool(flips(packet))
    return dict(control=counts, selected=flips(rows))


if __name__ == "__main__":
    print(json.dumps(main()))
