"""Синтетический граф переиспользования; проверка на отзывах настоящего Ledger."""
from collections import Counter
from copy import deepcopy
from itertools import combinations
import json

from continuum_next.ledger import Ledger
from continuum_next.selection import select_claims

sessions = [
    [("schema", [], ["api", "mirror"]), ("clock", [], ["ci"])],
    [("parser", ["schema"], ["suite", "ci"]), ("sync", ["clock"], ["agent", "mirror"])],
    [("release", ["parser", "sync"], ["suite", "agent"]), ("docs", [], ["manual"])],
]
log = Ledger()
parents, support = {}, {}
for rev, session in enumerate(sessions, 1):
    events = []
    for key, deps, sources in session:
        parents[key] = deps
        support[key] = set(sources)
        events.append(dict(kind="claim", id=key, text=key, requires=deps))
        for source in sources:
            events.append(dict(kind="evidence", id=f"{key}.{source}", source=source,
                               claim=key, text="Проверено", stance="supports",
                               version="meter", conditions="local", project_version="r1"))
    log.publish(events, f"author{rev}", rev)


def loss(gone):
    copy = deepcopy(log)
    entries = [dict(kind="withdraw", target=k, reason="Нет источника")
               for k, row in copy.evidence.items() if row["source"] in gone]
    if entries:
        copy.publish(entries, "reader", 4)
    packet = copy.packet(dict(workspace="lab", id="past", version="r1", revision=3 + bool(entries), head="lab"))
    response = select_claims(packet, list(parents), strict=True, conditions="local", version="r1")
    return {item["id"] for item in response["excluded"]}


def local(gone, any_loss):
    unavailable = set()
    for key, deps in parents.items():
        broken = bool(support[key] & gone) if any_loss else support[key] <= gone
        if broken or unavailable.intersection(deps):
            unavailable.add(key)
    return unavailable


assert not loss(set())
sources = sorted(set.union(*support.values()))
warnings = {s: loss({s}) for s in sources}
metrics = {}
example = None
for count in (1, 2):
    rows = {name: Counter() for name in ("silent", "rehearsal", "touch", "count")}
    for failed in combinations(sources, count):
        gone = set(failed)
        actual = loss(gone)
        forecast = set.union(*(warnings[s] for s in failed))
        if not example and actual - forecast:
            example = dict(gone=failed, missing=sorted(actual - forecast))
        for name, predicted in dict(silent=set(), rehearsal=forecast, touch=local(gone, True),
                                    count=local(gone, False)).items():
            rows[name].update(targets=len(parents), lost=len(actual), alarms=len(predicted),
                              missed=len(actual - predicted), extra=len(predicted - actual))
    metrics[str(count)] = rows
print(json.dumps(dict(metrics=metrics, first_failure=example, prior_replays=len(warnings),
                      warnings={k: sorted(v) for k, v in warnings.items()})))
