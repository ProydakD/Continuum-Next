import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
exchange = import_module("experiments.tide.059.run")
routes = exchange.routes
shop = exchange.shop
folder = "formats-transfer-01"


def transfer(rows, ram, policy):
    depth, withdraw, veto, _ = policy
    adapted = [dict(r, withdrawn=r["withdrawn"] and withdraw)
               for r in rows if veto or r["stance"] == "supports"]
    return routes.eligible(adapted, ram, depth)


def decide(data, policies):
    answers = {}
    for key, rows, ram in data:
        options = [transfer(rows, ram, p) for p in policies]
        for r in "ABCD":
            votes = {r in lines for lines in options}
            if len(votes) == 1:
                answers[key, r] = votes.pop()
    return answers


def run():
    data = list(routes.snapshots(folder, "table"))
    depths = exchange.imported()
    foreign = [p for p in shop.policies if p[0] in depths]
    predictions = {}
    for i, g in enumerate(shop.checks.worlds()[:8]):
        if not g["next"]["correct"]["total"]:
            continue
        total = g["next"]["answer"]["total"]
        local = [p for p in shop.policies if shop.predict(g, p)[1] == total]
        joint = [p for p in local if p in foreign]
        predictions[i] = {name: decide(data, policies) for name, policies in
                          (("citations", foreign), ("receipt", local), ("both", joint),
                           ("full", [(8, True, True, True)]))}
    verified = {base.key(r) for r in base.load("scores", folder) if r["route"]}
    truth = {base.key(r): set(r["answer"]["eligible"]) for r in base.load("trials", folder)
             if r["role"] == "read" and base.key(r) in verified}
    assert set(truth) == {k for k, _, _ in data}

    def score(bits):
        wrong = sum(answer != (r in truth[k]) for (k, r), answer in bits.items())
        return [len(bits) - wrong, wrong]

    return {i: {m: score(bits) for m, bits in trial.items()} for i, trial in predictions.items()}


if __name__ == "__main__":
    print(json.dumps(run()))
