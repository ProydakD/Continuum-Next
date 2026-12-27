import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
routes = import_module("experiments.tide.054.run")
shop = import_module("experiments.tide.058.run")


def imported():
    groups = routes.archive.answers()
    data = [(k, rows) for k, rows, _ in routes.snapshots() if k[0] < 5]
    return [d for d in range(3)
            if all(any(routes.citations(rows, routes.closure(rows, r, d))
                       == set(groups[k]["table"]["sources"]) for r in "ABCD")
                   for k, rows in data)]


if __name__ == "__main__":
    groups = shop.checks.worlds()
    depths = imported()
    foreign = [p for p in shop.policies if p[0] in depths]
    results = []
    for i, g in enumerate(groups[:8]):
        if not g["next"]["correct"]["total"]:
            continue
        total = g["next"]["answer"]["total"]
        local = [p for p in shop.policies if shop.predict(g, p)[1] == total]
        joint = [p for p in local if p in foreign]
        results.append(dict(i=i, local=shop.test(groups[8:], local)["correct"],
                            joint=shop.test(groups[8:], joint) if joint else None))
    print(json.dumps(dict(depths=depths, foreign=shop.test(groups[8:], foreign), trials=results)))
