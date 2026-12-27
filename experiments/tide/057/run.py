import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
import re


def worlds():
    groups = {}
    for row in base.load("trials", "dispatch-01"):
        if row["arm"] != "writer":
            groups.setdefault(row["world"], {})[row["arm"]] = row
    return list(groups.values())


def unpack(group):
    payload = json.loads(group["journal"]["request"]["input"])
    journal = payload["record"]
    prices = {r["claim"]: tuple(map(int, re.findall(r"\d+", r["text"])))
              for r in journal["initial"] if r.get("claim") in list("ABCD")}
    return journal, payload["query"], prices


def truth(group):
    projected = json.loads(group["next"]["request"]["input"])["record"]["claims"]
    return {r["id"] for r in projected if r["id"] in "ABCD" and r["state"] == "supported"}


def subsets(prices, query, total):
    for mask in range(16):
        lines = {r for i, r in enumerate("ABCD") if mask & (1 << i)}
        if sum(prices[r][0] for r in lines) * query["hours"] == total:
            yield lines


if __name__ == "__main__":
    counts = dict(receipts=0, unique=0, yes=0, no=0, wrong=0, feasible_yes=0)
    for group in worlds():
        _, query, prices = unpack(group)
        row = group["next"]
        if row["correct"]["feasible"]:
            counts["feasible_yes"] += len(row["answer"]["feasible"])
        if not row["correct"]["total"]:
            continue
        options = list(subsets(prices, query, row["answer"]["total"]))
        counts["receipts"] += 1
        counts["unique"] += len(options) == 1
        if not options:
            continue
        yes = set.intersection(*options)
        no = set("ABCD") - set.union(*options)
        valid = truth(group)
        counts["yes"] += len(yes)
        counts["no"] += len(no)
        counts["wrong"] += len(yes - valid) + len(no & valid)
    print(json.dumps(counts))
