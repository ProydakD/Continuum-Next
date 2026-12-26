"""Локальная проверка анкеты; единица обмена — байт компактного JSON."""
from itertools import product
import json

from continuum_next.applicability import evaluate
from continuum_next.ledger import Ledger, canonical


def size(x):
    return len(canonical(x).encode())


def simulate(family):
    envs = ["dev", "test", "prod", "ci"]
    builds = [f"r{i}" for i in range(6)]
    known = list(product(envs, builds))
    log = Ledger()
    log.publish([dict(kind="claim", id="schema", text="Схема"),
                 dict(kind="claim", id="import", text="Импорт", requires=["schema"])], "a", 1)
    for i, (env, version) in enumerate(known):
        include = dict(dense=i != 0, repeated=i % 3 != 1, sparse=i % 7 == 0)[family]
        for j, claim in enumerate(["import", "schema"] if include else ["import"]):
            tag = f"obs{i}-{claim}"
            log.publish([dict(kind="evidence", id=tag, source=tag, claim=claim, stance="supports",
                              conditions=env, project_version=version, version="meter", text="OK")],
                        "b", 2 + i * 2 + j)
    packet = log.packet(dict(id="past", head="local", workspace="lab", revision=52))

    def usable(pair):
        env, version = pair
        return evaluate(packet, conditions=env, version=version, strict=True)["import"]["usable"]

    positive = [pair for pair in known if usable(pair)]
    negative = [pair for pair in known if pair not in positive]
    cases = list(product(envs + ["mobile"], builds + ["r6"]))
    targets = [usable(w) for w in cases]
    guarded = [a in envs and b in builds and (a, b) not in negative for a, b in cases]
    return dict(pairs=len(positive), n=len(cases), positive_bytes=size(positive),
                form_bytes=size([envs, builds, negative]),
                one_exchange_max=max(size(w) + size(usable(w)) for w in cases),
                errors=sum(x != y for x, y in zip(guarded, targets)),
                unsafe_without_bounds=sum(w not in negative and not usable(w) for w in cases))


print(json.dumps({f: simulate(f) for f in ("sparse", "dense", "repeated")}))
