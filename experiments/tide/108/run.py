import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from continuum_next.ledger import Ledger

bench = base.bench
training = [bench.measurement("a", "one"), bench.measurement("b", "two", hit=False)]


def publish(proof, trial):
    ledger = Ledger()
    claims = [dict(kind="claim", id=h, text=h) for h in bench.HYPOTHESES]
    ledger.publish(claims + [bench.plan(h) for h in bench.HYPOTHESES], "operator", 1)
    try:
        ledger.publish([proof, trial], "operator", 2)
    except ValueError:
        return False
    return True


def learn(pairs):
    fixed = cycle(102).train(base.history)
    assert all(publish(p, t) for p, t in pairs)
    return {k: v for k, v in base.learn(pairs).items() if k not in fixed
            and all(not publish(proof, trial | {k: pairs[1-i][0][v]})
                    for i, (proof, trial) in enumerate(pairs))}


if __name__ == "__main__":
    rule = learn(training)
    proof, trial = training[0]
    simple = {k: k for k in sorted(proof.keys() & trial.keys() - {"id", "kind"}
                                   - cycle(102).train(base.history).keys())}
    pairs = cycle(105).samples()[2]
    print(json.dumps({tag: [lens, base.score(lens, pairs)]
                      for tag, lens in [("teacher", rule), ("simple", simple)]}))
