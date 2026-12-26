"""Перенос минимального экзамена для незнакомого режима двух координат."""
from itertools import combinations, combinations_with_replacement, product
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import TARGET, choose, measurement, packet, withdraw


# В первом мире сортировка багажной бирки по совпадению двух штампов.
# Оба обязательны, любой один достаточен, или важен лишь один из двух.
def depot(conditions, missing, stamp):
    if None in stamp:
        return missing
    return (all(stamp), any(stamp), stamp[0], stamp[1])[conditions]


def exam():
    for length in range(1, len(cards) + 1):
        for subset in combinations(cards, length):
            book = {tuple(depot(*law, x) for x in subset): law for law in laws}
            if len(book) == len(laws):
                return subset, book
    raise AssertionError("Службы неразличимы")


def conflict(complete, stamps, retired=False):
    # Между мирами переходит только порядок осей и отношение к эталону.
    events = [measurement("b", "main")]
    for n, (edition, place) in enumerate(stamps):
        key = "foil" + str(n)
        version = {None: "git:unresolved", False: "build:1", True: TARGET["version"]}[edition]
        proof = measurement("b", key, hit=False, project_version=version)[0]
        if place is None:
            del proof["conditions"]
        elif not place:
            proof["conditions"] = "stage"
        events.append([proof])
        if retired:
            events.append([withdraw(proof["id"])])
    past = packet("past", *events)
    if complete:
        past["task"]["complete_basis"] = True
        for row in past["evidence"]:
            if "conditions" in row:
                row["measured"] = {"version": row["version"]}
    observation, = choose(now, past)["observations"]
    assert observation["reason"] in ("conflicting_evidence", "counted")
    return not observation["used"]


def evaluate(complete):
    answers = tuple(conflict(complete, [card]) for card in questions)
    law = decoder.get(answers)
    if law is None:
        return {"abstained": True, "answers": answers}
    fresh = [(card,) for card in cards if card not in questions]
    fresh.extend(combinations_with_replacement(cards, 2))
    mistakes = default_errors = 0
    for case in fresh:
        true = conflict(complete, case)
        mistakes += true != any(depot(*law, card) for card in case)
        default_errors += true != any(depot(0, True, card) for card in case)
    outside = sum(conflict(complete, [x], retired=True) != depot(*law, x) for x in cards)
    return dict(law=law, answers=answers, held_out=len(fresh), errors=mistakes,
                fixed_errors=default_errors, withdrawn_errors=outside, withdrawn_tests=len(cards))


laws = list(product(range(4), (False, True)))
cards = list(product((False, True, None), repeat=2))
questions, decoder = exam()
now = packet()
print(json.dumps(dict(laws=len(laws), cards=len(cards), questions=questions,
                      ordinary=evaluate(False), complete=evaluate(True))))
