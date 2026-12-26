"""Поток битов от локальных автоматов; четыре такта общего расписания."""
import json
from itertools import product, combinations

from continuum_next.applicability import evaluate

ticks = list(product(("prod", "dev"), ("v1", "v2")))
wires = {"A": [], "B": [], "C": ["A", "B"], "X": []}
claims = [dict(id=k, state="supported", requires=v) for k, v in wires.items()]


def emit(mask, enabled, skew):
    ever = {key: False for key in wires}
    for t in enabled:
        flash = {}
        for k, parents in wires.items():
            local = (t + int(skew and k == "B")) % len(ticks)
            flash[k] = bool(mask[k] & (1 << local)) and all(flash[p] for p in parents)
            ever[k] |= flash[k]
    return ever


def experiment(env=None, version=None):
    enabled = [t for t, (e, v) in enumerate(ticks) if env in (None, e) and version in (None, v)]
    scope = sum(1 << t for t in enabled)
    errors = {arm: dict(unsafe=0, missed=0) for arm in ("pair", "sync", "skew")}
    sample = None
    n = 0
    for a, b, c in product(range(16), repeat=3):
        mask = dict(A=a, B=b, C=c, X=5)
        obs = [dict(id=k + str(t), source=k + str(t), claim=k, version="meter",
                    project_version=v, conditions=e, withdrawal=None, stance="supports")
               for k, m in mask.items() for t, (e, v) in enumerate(ticks) if m & (1 << t)]
        oracle = evaluate(dict(task={}, claims=claims, evidence=obs),
                          strict=True, conditions=env, version=version)
        sync = emit(mask, enabled, False)
        pair = {k: bool(m & scope) for k, m in mask.items()}
        pair["C"] = all(x & y & scope for x, y in combinations((a, b, c), 2))
        if pair["C"] and not oracle["C"]["usable"] and sample is None:
            sample = mask
        for arm, result in [("pair", pair), ("sync", sync), ("skew", emit(mask, enabled, True))]:
            for key, use in result.items():
                if use != oracle[key]["usable"]:
                    errors[arm]["unsafe" if use else "missed"] += 1
        n += len(wires)
    return dict(decisions=n, errors=errors, pair_counterexample=sample)


print(json.dumps({"open": experiment(), "prod": experiment("prod"),
                  "dev2": experiment("dev", "v2")}))
