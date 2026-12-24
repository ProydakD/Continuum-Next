"""P3: программные испытания. Код стенда не входит в wheel."""

import hashlib
import json


STRATEGIES = ("S0", "S1", "E0", "E1", "N0", "N1", "B2", "FIX", "RESET", "LIST")
HISTORIES = ("shared", "own", "middle")
WINDOW = 8


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(wire(value).encode()).hexdigest()


def receipt(task, method, result, issuer="local"):
    return [task["step"], method, result, issuer, task["task"] + "." + method]
