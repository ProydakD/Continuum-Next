"""Synthetic schedules; the directory is transient and not part of the ticket."""
import json
from itertools import product


def resolve(roster, role):
    people = [person for person, duty in roster if duty == role]
    return people[0] if len(people) == 1 else None


def trial(strategy):
    sent = wrong = retained = eligible = total = 0
    for role, day, staffing in product(("review", "test"), (0, 1), range(3)):
        schedules = [
            [(f"person{shift}.{i}", duty) for i, duty in enumerate(("review", "test"))]
            for shift in range(2)
        ]
        if staffing == 0:
            schedules[day] = [(p, r) for p, r in schedules[day] if r != role]
        if staffing == 2:
            schedules[day].append(("person.extra", role))
        expected = f"person{day}.{int(role == 'test')}" if staffing == 1 else None
        if strategy == "name":
            ticket = (f"person0.{int(role == 'test')}",)
            recipient = ticket[0]
        else:
            ticket = (role, day if strategy == "future" else 0)
            recipient = resolve(schedules[ticket[1]], ticket[0])
        retained += "person" in str(ticket)
        eligible += expected is not None
        sent += recipient is not None and recipient == expected
        wrong += recipient is not None and recipient != expected
        total += 1
    return dict(correct=sent, eligible=eligible, wrong=wrong, named=retained, total=total)


print(json.dumps({s: trial(s) for s in ("name", "current_role", "future")}))
