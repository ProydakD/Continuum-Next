import json
from pathlib import Path
from tests import test_270_planning as bench


def rows(stem):
    return json.loads(Path(f"examples/{stem}.json").read_text("utf-8"))


def learn(pairs):
    first, trial = pairs[0]
    return {dest: source for dest in trial for source in first
            if all(dest in y and source in x and y[dest] == x[source] for x, y in pairs)}


def draft(rule, plan):
    return {dest: plan[key] for dest, key in rule.items()}


plans = {r["id"]: r for r in rows("plan") if r["kind"] == "experiment"}
history = [(plans[r["experiment"]], r) for stem in ("plan-failure", "plan-observation")
           for r in rows(stem)]
transfer = [(bench.plan(h), bench.measurement(h, h)[-1]) for h in bench.HYPOTHESES]


def score(rule, pairs):
    errors = [k for x, y in pairs for k, v in draft(rule, x).items() if y.get(k) != v]
    return dict(correct=len(rule)*len(pairs)-len(errors), errors=errors)


if __name__ == "__main__":
    rule = learn(history)
    x, y = history[0]
    simple = {k: k for k in sorted(x.keys() & y.keys() - {"id", "kind"})}
    print(json.dumps(dict(rule=rule, learned=score(rule, transfer), simple=score(simple, transfer))))
