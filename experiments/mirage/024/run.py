"""Каждая заявка отдельного автора. Идентификаторы переживают отзыв."""
import json
from itertools import product


def execute(orders, debt):
    balance = 1
    accepted = {}
    for i, delta in orders:
        if debt or balance + delta >= 0:
            accepted[i] = delta
            balance += delta
    return balance, accepted


def trial(debt):
    errors = negative = cases = 0
    witness = None
    for changes in product((-2, -1, 1, 2), repeat=4):
        orders = list(enumerate(changes))
        final, accepted = execute(orders, debt)
        for i in range(len(orders)):
            cases += 1
            rest = accepted.copy()
            shortcut = final - rest.pop(i, 0)
            negative += shortcut < 0
            expected, kept = execute(orders[:i] + orders[i+1:], debt)
            if (shortcut, rest) != (expected, kept):
                errors += 1
                if witness is None:
                    witness = dict(changes=changes, revoke=i, replay=expected,
                                   shortcut=shortcut, kept=kept, rest=rest)
    return dict(cases=cases, errors=errors, negative=negative, example=witness)


print(json.dumps(dict(limited=trial(False), debt=trial(True))))
