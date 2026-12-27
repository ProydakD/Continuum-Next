import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")

def project(batches):
    ids, sources = {}, {}

    def key(name):
        return "r" + str(ids.setdefault(name, len(ids)))

    def row(item):
        match item["kind"]:
            case "claim":
                return dict(kind="claim", text="x", id=key(item["id"]),
                            requires=list(map(key, item.get("requires", []))),
                            alternatives=list(map(key, item.get("alternatives", []))))
            case "evidence":
                stance = {"supports": "supports", "contradicts": "contradicts"}[item["stance"]]
                origin = sources.setdefault(item["source"], len(sources))
                return dict(kind="evidence", id=key(item["id"]), claim=key(item["claim"]),
                            text="x", source=f"s{origin}", stance=stance)
            case "withdraw":
                return dict(kind="withdraw", reason="x", target=key(item["target"]))
            case _:
                raise ValueError("outside claim fragment")

    return [[row(item) for item in batch] for batch in batches]


def renamed(batches):
    def rename(row):
        return {k: ("prefix." + v if k in {"id", "target", "claim", "source", "text", "reason", "test"}
                    else ["prefix." + x for x in v] if k in {"requires", "alternatives"} else v)
                for k, v in row.items()}
    return [[rename(row) for row in batch] for batch in batches]


if __name__ == "__main__":
    report = t.check(project)
    for case in t.cases:
        sample = t.capture(case)
        report[case]["invariant"] = project(sample) == project(renamed(sample))
    print(json.dumps(report))
