"""Синтетические толкования и контрпримеры из строгой оценки журнала."""
from itertools import combinations, product
import json

from continuum_next.applicability import evaluate
from continuum_next.ledger import Ledger

# Первый родитель со сменными источниками; второй — с единственным.
values = dict(K=("ci", "v2"), V=("ci", "v1"), E=("dev", "v2"), B=("dev", "v1"))


def oracle(case):
    book = Ledger()
    for i, (name, labels) in enumerate((("schema", case[:2]), ("tests", case[2:]), ("client", "K"))):
        rows = [dict(kind="claim", id=name, requires=["schema", "tests"] if i == 2 else [], text=name)]
        for j, label in enumerate(labels):
            env, version = values[label]
            tag = f"obs{i}{j}"
            rows.append(dict(kind="evidence", id=tag, source=tag, text="Проверено", claim=name,
                             version="meter", stance="supports", conditions=env, project_version=version))
        book.publish(rows, "author", i + 1)
    packet = book.packet(dict(workspace="lab", id="past", revision=3, head="seed"))
    return evaluate(packet, conditions="ci", version="v2", strict=True)["client"]["usable"]


def predict(model, case):
    left = [values[k] for k in case[:2]]
    right = values[case[-1]]
    if model == "split":
        return (any(e == "ci" for e, v in left) and any(v == "v2" for e, v in left)
                and right == values["K"])
    every, either, no_env, no_version = map(int, model)

    def good(pair):
        return (no_env or pair[0] == "ci") and (no_version or pair[1] == "v2")

    schema = (all if every else any)(good(pair) for pair in left)
    return bool((any if either else all)((schema, good(right))))


models = ["".join(m) for m in product("01", repeat=4)]
training = {k: oracle(k) for k in ("KKK", "KKV", "KKE", "KKB", "KBK", "BBK", "VVK", "EEK")}


def survivors(tickets, catalog):
    return [m for m in catalog if all(predict(m, t) == training[t] for t in tickets)]


chosen = next(t for n in range(len(training) + 1) for t in combinations(training, n)
              if len(survivors(t, models)) == 1)
exam = {"".join(k): oracle("".join(k)) for k in product(values, repeat=3) if "".join(k) not in training}
scores = {}
for group, catalog in (("known", models), ("open", models + ["split"])):
    scores[group] = {}
    for method, tickets in dict(none=[], first=list(training)[:len(chosen)], selected=chosen, all=training).items():
        kept = survivors(tickets, catalog)
        errors = [sum(predict(m, t) != v for t, v in exam.items()) for m in kept]
        scores[group][method] = dict(models=len(kept), wrong=sum(errors), worst=max(errors))
print(json.dumps(dict(selected=chosen, held_out=len(exam), scores=scores,
                      split_misses=[k for k, v in exam.items() if predict("split", k) != v])))
