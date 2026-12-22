"""Отдельный диспетчер одного нового пилота. Сеть только с --live и точным отпечатком."""
import argparse
from collections import Counter
from functools import partial
from pathlib import Path

from . import l, transport
from .codec import digest, load, require, save, wire
from .uncertainty import pair


def verify_attempts(folder, pin, slots, state):
    attempts = folder / "attempts"
    actual = set(attempts.glob("*.json")) if attempts.exists() else set()
    for path in actual:
        index = int(path.stem)
        reserve = load(folder / "external" / f"slot-{index:02}.reserve")
        require(index < state["reserved"] and reserve["plan"] == pin and load(path) ==
                {"slot": digest(slots[index]), "reservation": digest(reserve)}, "attempt drift")
    require(state["completed"] <= len(actual) <= state["reserved"], "attempt count drift")
    return len(actual)


def summary(folder, slots, state):
    answers = {}
    counts = {arm: Counter() for arm in ("R1", "R2")}
    for slot in slots:
        j = slot["index"]
        key = slot["project"]
        path = folder / "external" / f"slot-{j:02}.json"
        score = load(path)["assessment"] if path.exists() else None
        counts[slot["arm"]][score["category"] if score else "missing"] += 1
        answers.setdefault(key, {})[slot["arm"], slot["state"]] = score
    result = dict(assigned=len(slots), categories=counts, missing=state["missing"])
    if not state["missing"]:
        def vector(arm, metric):
            return [sum(int(v[arm, s][metric]) for s in ("valid", "changed"))/2 for v in answers.values()]
        result["paired"] = {m: pair(vector("R2", m), vector("R1", m)) for m in
                            ("accepted_wrong", "solved", "raw_choice_ok", "selective_recheck", "unjustified_refusal")}
    usage = state["observed"]
    if usage["with_cache_details"] == state["completed"] and state["completed"]:
        result["cache_adjusted_estimate_usd"] = (100 * usage["input_tokens"] + 500 * usage["output_tokens"]
                                                 - 90 * usage["cached_tokens_reported"]) / 10**9
    return result


def operation(command, folder, approve=None, live=False, stop_after=None):
    if command == "prepare":
        require(not live, "offline preparation only")
        pin = l.prepare(folder, transport.PILOT_SALT)
        save(folder / "intent.json", transport.intent(pin))
        return l.estimate(folder)
    plan, slots = l.inspect(folder)
    pin = digest(plan)
    require(wire(load(folder / "intent.json")) == wire(transport.intent(pin)), "pilot drift")
    if command == "estimate":
        return l.estimate(folder)
    if command == "check":
        return l.preflight(slots)
    if command in ("run", "resume"):
        require(live and approve == pin, "explicit --live and --approve PLAN required")
        return l.execute(folder, command, mode="external", approval=approve, stop_after=stop_after,
                         cancelled=lambda: (folder / "STOP").exists(), transport=partial(transport.send, folder, pin))
    state = l.execute(folder, command, mode="external")
    state["attempts"] = verify_attempts(folder, pin, slots, state)
    state["analysis"] = summary(folder, slots, state)
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "check", "estimate", "run", "resume", "status", "audit"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approve")
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    print(wire(operation(**vars(args))))
