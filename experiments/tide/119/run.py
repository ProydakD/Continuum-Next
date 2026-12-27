from itertools import combinations
import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "118/run.py"))
setup, ask = kit["setup"], kit["ask"]


def panel():
    versions, shocks = setup()
    joint = sum(shocks, [])
    target = ask(versions["asla", "aclock"], joint)
    matches = {edge: rows for edge, rows in versions.items() if ask(rows, joint) == target}
    template = shocks[0][0]
    probes = {r["id"]: [dict(template, claim=r["id"], text="Контрольный контраргумент")]
              for r in next(iter(matches.values())) if r["kind"] == "claim"}
    return matches, probes, [s[0]["claim"] for s in shocks]


def observations(matches, probes):
    return {edge: {name: tuple(sorted(ask(rows, batch).items())) for name, batch in probes.items()}
            for edge, rows in matches.items()}


def groups(table, tests):
    return len({tuple(row[t] for t in tests) for row in table.values()})


if __name__ == "__main__":
    matches, probes, original = panel()
    table = observations(matches, probes)
    choices = [tests for n in (1, 2) for tests in combinations(probes, n)
               if groups(table, tests) == len(matches)]
    print(json.dumps(dict(graphs=len(matches), old=groups(table, original),
                          all_groups=groups(table, probes), suites=choices)))
