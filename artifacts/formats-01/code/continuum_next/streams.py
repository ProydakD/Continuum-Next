"""????????????????? ???? Continuum 0.1. ???????? ?????? ? ?????? ??????? ??????."""
from __future__ import annotations

import re
from typing import Any

GROUPS = ("A", "B", "C")
KINDS = ("stock", "peak", "queue")
MAX_EVENTS = 10_000


def apply_batch(previous: dict | None, batch: dict) -> dict:
    kind = batch["series"]
    revision = batch["source_revision"]
    if kind not in KINDS or type(revision) is not int or revision < 1:
        raise ValueError("invalid series or source_revision")
    if previous and (previous["series"], previous["source_revision"]) != (kind, revision):
        raise ValueError("stream series or source_revision changed; use a new stream")
    changes = batch["changes"]
    through = previous["through"] if previous else 0
    if not isinstance(changes, list) or not changes or through + len(changes) > MAX_EVENTS:
        raise ValueError("expected a nonempty delta within the event limit")
    for pos, entry in enumerate(changes, through + 1):
        if (not isinstance(entry, list) or len(entry) != 3
                or type(entry[0]) is not int or entry[0] != pos):
            raise ValueError("expected consecutive [position, key, value] changes")
    initial = {} if kind == "queue" else dict.fromkeys(GROUPS, 50 if kind == "stock" else 0)
    state = _reduce(kind, previous["state"] if previous else initial,
                    [entry[1:] for entry in changes])
    if len(state) > 128:
        raise ValueError("queue limited to 128 distinct tickets")
    values = ({group: list(state.values()).count(group) for group in GROUPS}
              if kind == "queue" else state.copy())
    return {"stream": batch["stream"], "series": kind, "source_revision": revision,
            "through": through + len(changes), "state": state, "values": values,
            "priority": decide_priority(kind, values)["priority"]}


def _reduce(kind: str, initial: dict, events: list[list[Any]]) -> dict:
    state = initial.copy()
    for event in events:
        if not isinstance(event, list) or len(event) != 2:
            raise ValueError("expected [key, value] event")
        name, value = event
        if kind == "queue":
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name)
                    or value not in (*GROUPS, "X")):
                raise ValueError("invalid ticket assignment")
            state[name] = value
        else:
            if name not in GROUPS or type(value) is not int or abs(value) > 10**9:
                raise ValueError("invalid numeric event")
            if kind == "peak" and value < 0:
                raise ValueError("peak requires nonnegative readings")
            state[name] = state[name] + value if kind == "stock" else max(state[name], value)
    return state


def decide_priority(kind: str, values: dict[str, Any]) -> dict:
    """Использовать только три поданных числа; при равенстве выбрать A, затем B, затем C."""
    if kind not in KINDS or not isinstance(values, dict) or set(values) != set(GROUPS):
        raise ValueError("expected a known kind and exactly A, B, C")
    if any(type(n) is not int or (kind != "stock" and n < 0) for n in values.values()):
        raise ValueError("invalid decision values")
    rule = "minimum" if kind == "stock" else "maximum"
    target = min(values.values()) if kind == "stock" else max(values.values())
    tied = [k for k in GROUPS if values[k] == target]
    return {"priority": tied[0], "rule": rule, "version": 1, "tied": tied}
