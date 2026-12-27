import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from continuum_next.ledger import Ledger
from examples.planning_session import experiments

resolve = cycle(104).resolve
signature = cycle(107).signature
compare = cycle(109)
manual = dict(experiment="id", hypotheses="hypotheses", version="version", conditions="conditions")


def prepare(selected, rule, fill, guarded):
    original = signature(selected, rule)
    used = False

    def submit(current, proof, facts):
        nonlocal used
        if guarded and (used or signature(current, rule) != original
                        or proof["project_version"] != current["version"]
                        or proof["conditions"] != current["conditions"]):
            return None
        if proof["stance"] not in ("supports", "contradicts"):
            return None
        pair = resolve(proof, [current])
        if not pair:
            return None
        linked = fill(current, proof)
        if facts.keys() & (linked.keys() | {"outcome"}):
            return None
        trial = dict(facts | linked, outcome=pair[1])
        ledger = Ledger()
        claims = [c for c in experiments() if c["kind"] == "claim"]
        try:
            ledger.publish(claims + [current], "operator", 1)
            ledger.publish([proof, trial], "operator", 2)
        except ValueError:
            return None
        used = True
        return {k: v for k, v in ledger.attempts[trial["id"]].items() if k not in ("actor", "revision")}

    return submit


def evaluate(rule, fill, guarded):
    plans, control, pairs = cycle(105).samples()
    scores = dict(exact=0, repeat_blocked=0, conditions_blocked=0,
                  version_blocked=0, labels_blocked=0)
    for proof, trial in pairs:
        plan = next(p for p in plans+[control] if p["id"] == trial["experiment"])
        facts = {k: v for k, v in trial.items() if k not in (*manual, "source", "evidence_id", "outcome")}
        submit = prepare(plan, rule, fill, guarded)
        scores["exact"] += submit(plan, proof, facts) == trial
        scores["repeat_blocked"] += submit(plan, proof, facts) is None
        outs = plan["outcomes"]
        flipped = [dict(o, id=outs[1-i]["id"]) for i, o in enumerate(outs)]
        for label, p, obs in [
            ("conditions", plan, dict(proof, conditions="stage")),
            ("version", dict(plan, version="v2"), proof),
            ("labels", dict(plan, outcomes=flipped), proof)
        ]:
            submit = prepare(plan, rule, fill, guarded)
            scores[label+"_blocked"] += submit(p, obs, facts) is None
    return scores


if __name__ == "__main__":
    rule = compare.teacher.train(base.history)
    witness = compare.witness
    learned = compare.compose(rule, witness.learn(witness.training))
    print(json.dumps(dict(direct=evaluate(manual, compare.direct, False),
                          guarded=evaluate(manual, compare.direct, True),
                          learned=evaluate(rule, learned, True))))
