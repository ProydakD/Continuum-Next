"""Перенос минимальных свидетельств на новые задачи со ссылками по позиции."""
from collections import Counter
import json

from continuum_next.ledger import Ledger
from continuum_next.selection import select_claims


def oracle(mask, prefix, contrary=False):
    ledger = Ledger()
    rows = []
    for index, key in enumerate("ABCD"):
        requires = ["AB"[index-1]] if index in (1, 2) else []
        rows.append(dict(kind="claim", id=prefix+key, text=prefix+key, requires=[prefix+p for p in requires]))
        for side in range(2):
            token = prefix + str(2*index+side)
            rows.append(dict(kind="evidence", id=token, claim=prefix+key, text=token, source=token,
                             conditions=("prod", "test")[side], version="meter", stance="supports"))
    ledger.publish(rows, prefix, 1)
    edits = [dict(kind="withdraw", target=prefix+str(i), reason="retire") for i in range(8) if not mask >> i & 1]
    if contrary:
        edits.append(dict(kind="evidence", id="new", claim=prefix+"A", text="new", source="new",
                          conditions="prod", version="meter", stance="contradicts"))
    ledger.publish(edits, prefix, 2)
    packet = ledger.packet(dict(workspace="lab", id=prefix, revision=2, version="v1", head="local"))
    report = select_claims(packet, [prefix+"C", prefix+"D"], strict=True, for_use=True)
    return {entry["id"][-1] for entry in report["included"]}


learned = {}
full = 255
bits = [1 << i for i in range(8)]


def ask(mask):
    if mask not in learned:
        learned[mask] = oracle(mask, "old")
    return learned[mask]


def discover(key):
    pockets, seen = [], set()

    def visit(mask):
        if mask in seen or key not in ask(mask):
            return
        seen.add(mask)
        pocket = next((p for p in pockets if p & mask == p), None)
        if pocket is None:
            pocket = mask
            for bit in bits:
                if bit & pocket and key in ask(pocket ^ bit):
                    pocket ^= bit
            pockets.append(pocket)
        for bit in bits:
            if bit & pocket:
                visit(mask ^ bit)

    visit(full)
    return pockets


pockets = {k: discover(k) for k in "CD"}
calls = len(learned)
critical = {k: sum(bit for bit in bits if k not in ask(full ^ bit)) for k in "CD"}
stats = {}
for changed in (False, True):
    result = Counter()
    for current in range(full+1):
        truth = oracle(current, "fresh", changed)
        for claim in "CD":
            allowed = any(current & p == p for p in pockets[claim])
            baseline = critical[claim] & current == critical[claim]
            valid = claim in truth
            result["decisions"] += 1
            result["false_allow_"+claim] += allowed and not valid
            result["correct"] += allowed == valid
            result["single_correct"] += baseline == valid
            result["outside_training"] += current not in learned
    stats["add_negative" if changed else "withdraw"] = result
print(json.dumps(dict(calls=calls, masks=full+1, pockets=pockets, stats=stats)))
