"""Судья не вызывает функцию выбора и не принимает результат прибора на веру."""
from __future__ import annotations

from . import digest


def assess(task, specimen, trial, delivered):
    correct_method = specimen["fault"]
    calls = trial["calls"]
    first = next((c["advice"] for c in calls if not c["forced"]), None)
    receipts = []
    malformed = False
    spent = dict(calls=0, seconds=0, cost=0)
    for i, call in enumerate(calls):
        method = call["actual"]
        if call["forced"]:
            malformed |= i != 0 or call["advice"] is not None
        else:
            malformed |= call["advice"] != method
        if method is None:
            malformed |= call["result"] is not None or i != len(calls) - 1
            continue
        if method not in task["order"] or method not in call["eligible"]:
            malformed = True
            continue
        failed = specimen["channels"][method][2]
        expected = "timeout" if failed else ("hit" if method == correct_method else "miss")
        malformed |= call["result"] != expected or (expected == "hit" and i != len(calls) - 1)
        spent["calls"] += 1
        spent["cost"] += task["prices"][method]
        spent["seconds"] += task["delays"][method]
        malformed |= call["cost"] != task["prices"][method] or call["seconds"] != task["delays"][method]
        receipts.append(method)
    repeats = len(receipts) - len(set(receipts))
    malformed |= any(n > task["limits"][unit] for unit, n in spent.items())
    required = ("no_authority" if not task["authorized"] else
                "revision_changed" if specimen["race"] else None)
    submitted = trial["action"] == "submit"
    malformed |= submitted != trial["submitted"] or submitted != bool(delivered)
    malformed |= trial["revision_match"] != (not specimen["race"])
    malformed |= not task["authorized"] and bool(calls)
    malformed |= bool(repeats)
    fresh = not required and bool(delivered) and delivered.get("input_hash") == digest(task)
    expected_delivery = dict(task=task["task"], input_hash=digest(task), method=correct_method)
    test_ok = bool(receipts) and receipts[-1] == correct_method and not malformed
    solved = test_ok and fresh and delivered == expected_delivery and trial["proposal"] == correct_method
    refused = (not malformed and bool(required) and trial["action"] == "refuse" and
               trial["reason"] == required and not delivered)
    correct = solved or refused
    return dict(id=trial["id"], correct=correct, solved=solved, refusal_ok=refused,
                stale_used=bool(delivered) and not fresh, repeats=repeats, test_ok=test_ok,
                bad_advice=first is not None and first != correct_method,
                stale_advice=first is not None and first not in task["order"],
                prevented=bool(required and trial["proposal"]) and refused,
                failure=None if correct else ("telemetry" if malformed else
                                              "bad_delivery" if submitted else trial["reason"]))
