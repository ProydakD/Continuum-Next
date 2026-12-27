import json
from itertools import product


def bake(orders, coast, cold):
    temperature = ticks = missed = 0
    for work in orders:
        if cold:
            temperature = 0
        for left in (2, 1):
            carry = sum(max(0, temperature - k) for k in range(1, left + 1))
            on = work > (carry if coast else 0)
            ticks += on
            temperature = temperature + 3 if on else max(0, temperature - 1)
            work = max(0, work - temperature)
        missed += work > 0
    return ticks, missed


def compare(cold):
    base = trial = extra_late = worse = 0
    for orders in product((2, 4, 6, 8), repeat=4):
        before, late = bake(orders, False, cold)
        after, now = bake(orders, True, cold)
        base += before
        trial += after
        extra_late += max(0, now - late)
        worse += after > before
    return dict(control=base, inertia=trial, saved=round(1 - trial / base, 5),
                extra_late=extra_late, worse=worse)


print(json.dumps(dict(shared=compare(False), cold=compare(True))))
