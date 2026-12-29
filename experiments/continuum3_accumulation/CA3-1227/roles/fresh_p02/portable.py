"""Проверка из архива, без внепакетных импортов, исходников продукта или Docker."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
SLOTS = list(range(1, 9))
VARIANTS = ("baseline", "reference", "alternative", "wrong")
EXPECTED = dict(zip(VARIANTS, ("absent", "ok", "ok", "behavior")))
FIELDS = ("slot", "step", "key", "stratum", "ancestors", "task", "judge")
LABELS = ("reuse", "revised", "unrelated", "novel")
ALPHABET = {"ok", "absent", "behavior", "mutation", "parse", "api", "error", "timeout"}
PLAN = "7f643fddcc160496f94a675f22ba21b4b186f05379b41fbb0864b9ef11fea196"


def need(value, message):
    if not value:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def is_hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def read(name):
    return (HERE / name).read_bytes()


def checksum(name):
    return sha(read(name))


def inventory():
    expected = {}
    for line in read("SHA256SUMS").decode("utf8").splitlines():
        key, sep, path = line.partition("  ")
        need(is_hash(key) and sep and path and path not in expected, "Invalid inventory")
        expected[path] = key
    actual = {}
    for path in HERE.rglob("*"):
        need(not path.is_symlink(), "Unexpected symbolic link")
        relative = path.relative_to(HERE).as_posix()
        if path.is_file() and relative != "SHA256SUMS" and "__pycache__" not in path.parts:
            actual[relative] = sha(path.read_bytes())
    need(expected == actual, "Public inventory differs")
    return len(actual)


def cards(reg):
    return b"".join(encode({k: row[k] for k in FIELDS}) for row in reg["rows"])


def revision_chain(latest):
    visited = set()
    chain = []
    cursor = latest
    while cursor is not None:
        need(is_hash(cursor) and cursor not in visited, "Bad registration chain")
        visited.add(cursor)
        raw = read("registrations/" + cursor + ".json")
        reg = json.loads(raw)
        need(raw == encode(reg) and sha(raw) == cursor, "Damaged registration")
        chain.append((cursor, reg))
        cursor = reg["parent"]
    for folder, ext in (("registrations", ".json"), ("runs", ".jsonl")):
        need({p.name for p in (HERE / folder).iterdir()} == {h + ext for h in visited},
             "Missing or detached registration material")
    return list(reversed(chain))


def validate(reg, prior):
    need(reg["version"] == 1 and reg["plan"] == PLAN == checksum("PLAN.md"), "Method changed")
    need(reg["trials"] == 3 and reg["seeds"] == [7100, 7101, 7102], "Invalid repetitions")
    need(reg["expected"] == EXPECTED, "Expected behavior changed")
    need(sha(cards(reg)) == reg["cards"], "Index binding failure")
    need(all(is_hash(reg[k]) for k in ("runner", "api", "authoring", "links")), "Invalid metadata hash")
    base = reg["base"]
    need(base["rev"] == "190c4946f5a5b8a49265e2fd3ad971f05a91a25c"
         and base["key"] == "after:p02-" + base["rev"][:16], "Not the post-200 state")
    need(base["file_count"] == 247 and base["editable"] == 242, "Unexpected input universe")
    for field in ("snapshot", "visible", "files", "allowed", "bridge", "description", "hints", "post"):
        need(is_hash(base[field]), "Invalid state binding")
    inputs = reg["inputs"]
    older = inputs["previous_tasks"]
    need(len(older) == len(set(older)) == 240 and all(map(is_hash, older)), "Invalid prior task set")
    need(all(is_hash(inputs[k]) for k in ("entries", "transitions", "cards", "probes")), "Invalid history")
    rows = reg["rows"]
    need([r["slot"] for r in rows] == SLOTS, "Missing or misplaced slot")
    need(all(len({r[k] for r in rows}) == 8 for k in ("key", "task", "judge")), "Duplicate task")
    need(reg["scope"] and sorted(set(reg["scope"])) == reg["scope"]
         and set(reg["scope"]) <= set(SLOTS), "Invalid replay scope")
    if prior is None:
        need(reg["scope"] == SLOTS and not reg["correction"], "Incomplete first registration")
    else:
        need(prior["base"] == base and prior["inputs"] == inputs and reg["correction"], "Unbound correction")
        if (reg["api"], reg["runner"]) != (prior["api"], prior["runner"]):
            need(reg["scope"] == SLOTS, "Runtime correction without complete replay")
    for row in rows:
        number = row["slot"]
        need(row["step"] == 200 and row["stratum"] == LABELS[(number-1)//2], "Invalid slot class")
        need(re.fullmatch("p02-fresh-[0-9a-f]{16}", row["key"]), "Invalid task key")
        ancestors = row["ancestors"]
        need(bool(ancestors) == (number < 7) and ancestors == sorted(set(ancestors))
             and all(type(n) is int and 0 < n < 190 for n in ancestors), "Invalid predecessor")
        need(row["task"] not in older and row["checks"] == 5, "Task overlap or invalid coverage")
        need(all(is_hash(row[k]) for k in ("task", "judge", "script", "proof")), "Invalid package")
        edits = row["variants"]
        need(set(edits) == set(VARIANTS) and len({v["edits"] for v in edits.values()}) == 4,
             "Missing or repeated variant")
        need(edits["baseline"] == dict(files=0, lines=0, edits=sha(encode({}))), "Nonempty baseline")
        for label in VARIANTS[1:]:
            item = edits[label]
            need(is_hash(item["edits"]) and 1 <= item["files"] <= 5 and 1 <= item["lines"] <= 220,
                 "Edit exceeds allowed scope")
        if prior is not None:
            old = prior["rows"][number - 1]
            need(all(old[k] == row[k] for k in FIELDS if k != "judge"), "Task selection changed")
            need(number in reg["scope"] or old == row, "Unreplayed correction")


def validate_trial(entry, start, target):
    raw = entry["raw"]
    verdict = entry["verdict"]
    if raw is None:
        need(entry["status"] == "deviation" and verdict["success"] == 0, "Invalid redaction")
        return False
    need(set(raw) == {"ok", "output"} and type(raw["ok"]) is bool, "Invalid bridge report")
    prefix, _, body = raw["output"].partition(":")
    statuses = body.split(",")
    need(prefix == "F02" and len(statuses) == 3 and set(statuses) <= ALPHABET, "Unverified report")
    stable = len(set(statuses)) == 1
    passed = raw["ok"] and statuses == ["ok"] * 3
    reason = "pass" if passed else "mismatch"
    if not stable:
        reason = "unstable"
    if set(statuses).intersection({"error", "timeout"}):
        reason = "candidate_error"
    evidence = {"attempts": 3, "checks": 5, "stable": stable, "receipt": sha(encode(raw))}
    need(verdict == dict(success=int(passed), reason=reason, evidence=evidence), "Incorrect verdict")
    trace = encode(start) + encode(dict(result=verdict, raw=raw))
    need(sha(trace) == entry["trace"], "Trace differs from reconstructed receipt")
    valid = statuses == [target] * 3 and raw["ok"] == (target == "ok")
    need(entry["status"] == ("match" if valid else "deviation"), "Incorrect expectation")
    return valid


def verify_runs(uid, reg, previous_time, active):
    registered = datetime.fromisoformat(reg["registered"])
    need(previous_time is None or registered >= previous_time, "Out-of-order re-registration")
    last_time = registered
    expected = [(n, slot, kind) for n in (1, 2, 3) for slot in reg["scope"] for kind in VARIANTS]
    records = read("runs/" + uid + ".jsonl").splitlines(keepends=True)
    need(0 < len(records) <= len(expected), "Invalid number of calls")
    for slot in reg["scope"]:
        active[slot] = {}
    previous = uid
    failures = 0
    for index, chunk in enumerate(records, 1):
        entry = json.loads(chunk)
        n, slot, kind = expected[index - 1]
        spec = reg["rows"][slot - 1]
        start = dict(registration=uid, previous=previous, number=index, trial=n, slot=slot,
                     key=spec["key"], judge=spec["judge"], variant=kind,
                     edits=spec["variants"][kind]["edits"], started=entry["started"])
        need(chunk == encode(entry) and all(entry[k] == v for k, v in start.items()), "Broken receipt chain")
        started = datetime.fromisoformat(entry["started"])
        finished = datetime.fromisoformat(entry["finished"])
        need(last_time <= started <= finished, "Unordered or overlapping calls")
        last_time = finished
        previous = sha(chunk)
        if entry["status"] == "infrastructure":
            need(index == len(records) and is_hash(entry["detail"]), "Invalid interruption record")
            failures += 1
            break
        valid = validate_trial(entry, start, EXPECTED[kind])
        failures += not valid
        active[slot][(kind, n)] = valid
    else:
        need(len(records) == len(expected), "Incomplete launch")
    return last_time, len(records), failures


def main():
    count = inventory()
    latest = read("CURRENT").decode("ascii").strip()
    chain = revision_chain(latest)
    prior = None
    last_time = None
    active = {}
    launches = deviations = 0
    for uid, reg in chain:
        validate(reg, prior)
        last_time, measured, failed = verify_runs(uid, reg, last_time, active)
        launches += measured
        deviations += failed
        prior = reg
    need(prior["api"] == checksum("fresh.py") and prior["runner"] == checksum("run.py"), "Adapter changed")
    need(cards(prior) == read("cards.jsonl"), "Final cards changed")
    need(all(len(active[s]) == 12 and all(active[s].values()) for s in SLOTS), "Unstable effective matrix")
    print(f"OK p02 S200: {count} files, {len(chain)} registrations, {launches} receipts, "
          f"{deviations} archived deviations, 96/96 effective matches; offline integrity only.")


if __name__ == "__main__":
    main()
