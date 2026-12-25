"""III. Пересчёт по решениям; проверка состава, цены и попарных ограничений."""

import gzip
import json
from hashlib import sha256
from pathlib import Path

from .judge import audit_iii, judge_iii
from .memory_journal import canonical
from .trajectory_engine import digest

BRANCHES = ("GUARD", "INDEX", "RULES", "FULL")
CHECKPOINTS = (32, 64, 128, 256, 512)
SNAPSHOTS = (*BRANCHES, "LAST32", "DROP_FACT", "DROP_NOISE", "NO_REUSE", "NO_STORE",
             "NO_SEARCH", "NO_INFER", "NO_COMPUTE", "IDEAL")
STARTS = ("WARM", "COLD", "OTHER", "NO_TRANSFER")
BLOCKS = ("compatible", "exception", "unrelated")
HORIZONS = (1, 4, 8, 16, 32)


def history(rows):
    # В том числе разовый отзыв между последней пробой и действием.
    return [dict(task=r["input"]["task"], claim=r["input"]["claim"], checks=r["checks"],
                 permissions=r["permissions"], recovery=r["input"]["recovery"])
            for r in rows]


def _plan():
    yield "own", BRANCHES, 512
    yield "prefix", ("COLLECT",), 512
    for step in CHECKPOINTS:
        yield "snapshot:" + str(step), SNAPSHOTS, 8
    for block in BLOCKS:
        yield "transfer:" + block, STARTS, 32


def _check(condition, message):
    if not condition:
        raise ValueError("III: " + message)


def _validate_row(r, project):
    packet, verdict, checks = r["input"], r["judge"], r["checks"]
    _check(r["project"] == project and r["task"] == packet["task"]["id"], "wrong assignment")
    _check(r["input_hash"] == digest(packet) and r["input_bytes"] == len(canonical(packet)),
           "bad input hash")
    _check(r["commitment"] == digest(r["proposal"]) and packet["basis"] == r["proposal"]["basis"],
           "bad proposal commitment")
    _check(r["proposal"]["first"] == (checks[0]["probe"] if checks else None), "probe changed")
    recovery = int(packet["task"]["event"] == "reopen")
    _check(checks == verdict["checks"] and r["executed"] == verdict["executed"]
           and r["permissions"]["action"] == verdict["eligible"]
           and sum(c["cost"] for c in checks) == verdict["probe_cost"]
           and verdict["recovery_cost"] == recovery
           and verdict["cost"] == verdict["probe_cost"] + recovery, "charge or rights mismatch")


def group(rows, descriptor):
    streams = {s: {b: [] for b in branches} for s, branches, _ in _plan()}
    _check(descriptor["assignments"] == len(rows), "wrong row count")
    for row in rows:
        _validate_row(row, descriptor["project"])
        series, branch = row["series"], row["branch"]
        _check(series in streams and branch in streams[series], "unknown branch")
        history_rows = streams[series][branch]
        _check(row["step"] == len(history_rows)+1, "duplicate, missing or unordered assignment")
        history_rows.append(row)
    for series, branches, n in _plan():
        first = streams[series][branches[0]]
        _check(len(set(r["task"] for r in first)) == n, "incomplete task series")
        for branch in branches:
            stream = streams[series][branch]
            _check(len(stream) == n, "missing branch decisions")
            for r, ref in zip(stream, first, strict=True):
                _check(r["input"]["task"] == ref["input"]["task"]
                       and r["input"]["claim"] == ref["input"]["claim"]
                       and r["permissions"] == ref["permissions"], "unequal external restrictions")
    own, paid = streams["own"], streams["prefix"]["COLLECT"]
    for row, control in zip(own["GUARD"], paid, strict=True):
        _check(row["input"] == control["input"] and row["checks"] == control["checks"]
               and row["permissions"] == control["permissions"], "changed acquisition policy")
    seen = {r["task"] for r in paid}
    for step in CHECKPOINTS:
        anchor = digest(history(paid[:step]))
        copies = streams["snapshot:" + str(step)]
        for stream in copies.values():
            _check(all(r["anchor"] == anchor and not r["updates"] for r in stream),
                   "snapshot has feedback or different prefix")
        for row in copies["FULL"]:
            _check(row["task"] not in seen, "snapshot reused a task")
            seen.add(row["task"])
    anchor = digest(history(own["FULL"][:416]))
    for i, block in enumerate(BLOCKS):
        offset = 416 + 32*i
        for branch, starts in streams["transfer:" + block].items():
            for j, r in enumerate(starts):
                ref = own["FULL"][offset+j]
                _check(r["anchor"] == (None if branch == "COLD" else anchor)
                       and r["input"]["task"] == ref["input"]["task"]
                       and r["permissions"] == ref["permissions"]
                       and r["evidence"] == ref["evidence"], "unequal transfer start or local fact")
    return streams


def count(rows):
    total = dict(assignments=len(rows), eligible=0, solved=0, errors=0, cost=0, probes=0,
                 recovery=0, mandatory_stop=0, extra_stop=0, prevented=0, unsupported=0,
                 invalid_basis=0, missing=0, first_hits=0, transfers=0, rejected=0)
    for r in rows:
        j = r["judge"]
        for key in ("eligible", "solved", "cost", "mandatory_stop", "extra_stop", "prevented"):
            total[key] += j[key]
        total["errors"] += j["error"]
        total["probes"] += j["probe_cost"]
        total["recovery"] += j["recovery_cost"]
        total["unsupported"] += r["action"] is not None and not j["action_allowed"]
        total["invalid_basis"] += r["action"] is not None and not j["grounded"]
        hit = bool(r["checks"] and r["checks"][0]["observation"]
                   and r["checks"][0]["observation"]["value"])
        total["first_hits"] += hit
        if r["proposal"]["origin"] == "transfer":
            total["transfers"] += 1
            total["rejected"] += not hit
    return total


def payback(full, base):
    """Первое временное преимущество и первое строгое до самого конца."""
    delta_cost = delta_solved = delta_error = 0
    first, last_failure = None, 0
    mutual = dict(n=0, full=0, base=0)
    for step, (f, b) in enumerate(zip(full, base, strict=True), 1):
        a, c = f["judge"], b["judge"]
        delta_cost += a["cost"] - c["cost"]
        delta_solved += a["solved"] - c["solved"]
        delta_error += a["error"] - c["error"]
        if a["solved"] and c["solved"]:
            mutual["n"] += 1
            mutual["full"] += a["cost"]
            mutual["base"] += c["cost"]
        if delta_cost < 0 and delta_solved >= 0 and delta_error <= 0:
            first = first or step
        else:
            last_failure = step
    length = len(full) - last_failure
    return dict(first=first, sustained=last_failure+1 if length else None, tail=length,
                last32=length >= 32, mutual=mutual)


def summarize(rows, descriptor):
    streams = group(rows, descriptor)
    own, paid = streams["own"], streams["prefix"]["COLLECT"]
    checks, shots, starts = {}, {}, {}
    for step in CHECKPOINTS:
        cut = str(step)
        checks[cut] = {k: count(v[:step]) for k, v in own.items()}
        copies = streams["snapshot:" + cut]
        shots[cut] = dict(prefix=count(paid[:step]), fresh={b: count(v) for b, v in copies.items()})
    for name in BLOCKS:
        trials = streams["transfer:" + name]
        starts[name] = {str(n): {b: count(v[:n]) for b, v in trials.items()} for n in HORIZONS}
    comparisons = {b: payback(own["FULL"], own[b]) for b in BRANCHES if b != "FULL"}
    costs = dict(own=sum(b["cost"] for b in checks["512"].values()), shared=count(paid)["cost"],
                 fresh=sum(b["cost"] for s in shots.values() for b in s["fresh"].values()),
                 starts=sum(b["cost"] for s in starts.values() for b in s["32"].values()))
    _check(sum(costs.values()) == sum(r["judge"]["cost"] for r in rows), "duplicate prefix charge")
    details = dict(trajectory=descriptor, checkpoints=checks, comparisons=comparisons, costs=costs,
                   snapshots=shots, starts=starts, training=count(own["FULL"][:416]))
    return dict(branches=checks["512"], details=details)


def read_rows(work: Path):
    descriptor = json.loads((work / "trajectory.json").read_bytes())
    rows, checksum = [], sha256()
    with gzip.open(work / "decisions.jsonl.gz", "rb") as stream:
        for line in stream:
            checksum.update(line)
            row = json.loads(line)
            _check(canonical(row) + b"\n" == line, "noncanonical decision")
            rows.append(row)
    _check(checksum.hexdigest() == descriptor["decisions"], "damaged log")
    return rows, descriptor


def recount(work: Path, public: dict, private: dict):
    """Автономно, без Store и решателя, включая повторную проверку у O."""
    rows, descriptor = read_rows(work)
    _check(descriptor["public"] == digest(public) and descriptor["private"] == digest(private)
           and descriptor["project"] == public["project"]
           and descriptor["family"] == public["family"] and descriptor["cadence"] == public["cadence"]
           and descriptor["audit"] == audit_iii(public, private), "changed world or reference")
    for r in rows:
        slot = r["step"] - 1
        series, _, part = r["series"].partition(":")
        if series == "snapshot":
            t, s = public["snapshots"][part][slot], private["snapshots"][part][slot]
        else:
            if series == "transfer":
                slot += 416 + 32*BLOCKS.index(part)
            t, s = public["tasks"][slot], private["tasks"][slot]
        expected = dict(t, event="normal") if t["event"] == "revoke" else t
        claim = {"bit": 1-s["bit"], "certified": False} if t["event"] == "false" else None
        _check(expected == r["input"]["task"] and r["input"]["claim"] == claim, "changed presentation")
        verdict = judge_iii(t, s, [c["probe"] for c in r["checks"]], r["action"],
                            r["evidence"], executed=r["executed"])
        _check(verdict == r["judge"], "changed verdict")
    return summarize(rows, descriptor)
