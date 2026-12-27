from itertools import combinations
import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "119/run.py"))
lesson = kit["kit"]["kit"]
ask, groups, observations = (kit[k] for k in ("ask", "groups", "observations"))


def shortest(table, names):
    for size in range(1, len(names)+1):
        for suite in combinations(names, size):
            if groups(table, suite) == len(table):
                return suite
    return ()


def exam():
    seed, drift, _ = lesson["lesson"]()
    rows = [lesson["clone"](record, k) for k in "abc" for record in seed["claims"] + seed["evidence"]]
    next(row for row in rows if row["id"] == "csla").pop("requires")
    matches = {edge[1]: variant for edge, variant in lesson["candidates"](rows) if edge[0] == "csla"}
    template = next(iter(kit["panel"]()[1].values()))[0]
    batches = {targets: [dict(template, id=f"test{i}", claim=k) for i, k in enumerate(targets)]
               for n in (1, 2) for targets in combinations(matches, n)}
    table = observations(matches, batches)
    singles = shortest(table, [k for k in batches if len(k) == 1])
    suite = shortest(table, batches)
    answers = {tuple(row[name] for name in suite): parent for parent, row in table.items()}
    correct = 0
    for parent, variant in matches.items():
        response = tuple(tuple(sorted(ask(variant, batches[name]).items())) for name in suite)
        correct += answers.get(response) == parent
    unknown = tuple(tuple(sorted(ask(rows, batches[name]).items())) for name in suite)
    # После первой проверки отдельно измеряем цену включения отказа в контракт.
    expanded = dict(table, **observations({"absent": rows}, batches))
    guarded = shortest(expanded, batches)
    return dict(guarded=guarded, guarded_classes=groups(expanded, guarded), graphs=len(matches), batches=len(batches), single_only=singles, suite=suite,
                correct=correct, unknown=answers.get(unknown),
                key={"|".join(dict(row)["csla"] for row in code): parent for code, parent in answers.items()})


if __name__ == "__main__":
    print(json.dumps(exam()))
