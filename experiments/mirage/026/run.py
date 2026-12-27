"""Истинное намерение при t0 не равно наблюдаемой записи при t1."""
import json
from itertools import product


def tally(worlds, decision):
    mistakes = missed = hits = 0
    for intent, possible, required, reversed_later in worlds:
        record = possible and (required or (intent != reversed_later))
        inferred = decision(record)
        mistakes += inferred and not intent
        missed += intent and not inferred
        hits += inferred and intent
    return dict(false_yes=mistakes, missed=missed, hits=hits)


worlds = list(product((False, True), repeat=4))
print(json.dumps({
    "worlds": len(worlds),
    "literal": tally(worlds, lambda record: True),
    "by_action": tally(worlds, bool),
    "stable_free_choice": tally([w for w in worlds if w[1:] == (True, False, False)], bool),
    "no_change_of_mind": tally([w for w in worlds if not w[3]], bool),
}))
