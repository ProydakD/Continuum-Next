"""Static cross-check of the 200 frozen p05 main entries and historical evidence, no JS."""
from collections import Counter
from hashlib import sha1, sha256
from pathlib import Path
import json
import sys
import zipfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
SECRET = LAB / "private/sensitivity_p05"
FROZEN = LAB / "private/locked-hist05"
PRE = LAB / "private/preflight/p05/all1"
EVIDENCE = LAB / "evidence/witness-p05-bridge1"
BRIDGE = LAB / "roles/bridge_p05"
FIELD = LAB / "roles/field_p05"
CASES = LAB / "private/field_p05"
DESIGN = tuple(range(1, 201, 4))
sys.path.insert(0, str(BRIDGE))
import bridge
import freeze


def sha(b):
    return sha256(b).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(obj):
    return sha(encode(obj))


def lines(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


def read(path):
    return json.loads(path.read_bytes())


def demand(ok, name):
    if not ok:
        raise ValueError(name)


def verified(path, checksum):
    body = path.read_bytes()
    demand(sha(body) == checksum, "content mismatch")
    return body


def put(path, content):
    if path.exists():
        demand(path.read_bytes() == content, f"different artifact already exists: {path.name}")
    else:
        with path.open("xb") as h:
            h.write(content)


def locked():
    return [e for e in lines(FROZEN / "entries.jsonl") if not e["slot"]]


def load_material(e):
    key = e["key"]
    card = bridge._INDEX["cards"][key]
    path = CASES / card["meta"]
    meta = json.loads(verified(path, card["meta_sha"]))
    return card, path.parent, meta


def version_sources(e):
    card, folder, meta = load_material(e)
    name, = meta["allowed"]
    versions = {}
    for kind in ("visible", "reference", "wrong"):
        expect = meta["visible"][name] if kind == "visible" else meta[kind]
        raw = verified(folder / kind / name, expect)
        versions[kind] = freeze.project(name, raw)[0]
    return name, versions


def oid(raw):
    return sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def validate_witness(e, rec, card, versions, name, judge):
    step = e["step"]
    signatures = {}
    for variant in ("parent", "reference", "wrong"):
        proof = read(EVIDENCE / f"{step:03d}-{variant}.json")
        edits = {} if variant == "parent" else {name: sha(versions[variant])}
        demand(proof["ok"] and proof["trial"] == dict(edit=digest(edits), id=e["key"],
               judge=judge, step=step, variant=variant), "witness alignment")
        outcome = proof["assessment"]
        evidence = outcome["evidence"]
        good = variant == "reference"
        demand(outcome["success"] == int(good) and evidence["complete"] and
               evidence["runs"] == card["runs"] and evidence["vectors"] == 1 and
               evidence["contract_passed"] == int(good) and
               (evidence["failures"] == 0) == good, "witness sensitivity")
        signatures[variant] = {k: evidence[k] for k in ("failures", "check_sha256")}
    seen = set()
    for ref in rec["receipts"]:
        record = json.loads(verified(FIELD / ref["path"], ref["sha256"]))
        arm = record["arm"]
        answer, = [v["answer"] for v in record["result"] if v["name"] == str(e["issue"])]
        suite = answer["suite"]
        demand("error" not in answer and "nonAssertion" not in suite and
               suite["failed"] == signatures[arm]["failures"] and suite["run"] == card["runs"] and
               answer["contract"][0]["pass"] == (arm == "reference"), "individual receipt")
        signatures[arm]["option_errors"] = suite.get("optionErrors", 0)
        signatures[arm]["equal_raw"] = sha(encode(answer) + b"\n") == signatures[arm]["check_sha256"]
        seen.add((arm, record["trial"]))
    demand(len(rec["receipts"]) == len(seen) == 9, "field repeats")
    demand(all((variant, repeat) in seen for variant in signatures for repeat in (1, 2, 3)),
           "field arms")
    return signatures


def audit():
    start = read(EVIDENCE / "start.json")["inputs"]
    entries_hash = start["enrollment"]
    demand(sha((BRIDGE / "bridge.py").read_bytes()) == start["bridge"], "witness bridge")
    demand(sha((PRE / "entries.jsonl").read_bytes()) == sha((FROZEN / "entries.jsonl").read_bytes())
           == entries_hash == read(PRE / "summary.json")["entries"], "enrollment")
    ordered = lines(LAB / "private/chronology_p05/diagnostic.jsonl")
    items = [(e, m, p) for e, m, p in zip(lines(FROZEN / "entries.jsonl"),
             lines(FROZEN / "metadata.jsonl"), lines(PRE / "measurements.jsonl"), strict=True)
             if not e["slot"]]
    scopes = lines(EVIDENCE / "scope.jsonl")
    demand(len(items) == len(scopes) == len(ordered) == 200 and
           len({e["key"] for e, _, _ in items}) == 200, "selection")
    registry = {r["id"]: r for r in lines(FIELD / "stable.jsonl")}
    inventory = {r["key"]: r for r in lines(BRIDGE / "inventory/v5/inventory.jsonl")}
    maps = read(bridge._FOLDER / "redactions.json")["source"]
    summary = []
    seen = set()
    with zipfile.ZipFile(bridge._FOLDER / "bundle.zip") as archive:
        def snapshot(rev):
            raw = archive.read(rev)
            spec = bridge._INDEX["snapshots"][rev]
            files = json.loads(raw)
            demand(sha(raw) == spec["sha"] and len(files) == spec["count"], "snapshot")
            for h in files.values():
                if h not in seen:
                    demand(sha(archive.read(h)) == h, "projected blob")
                    seen.add(h)
            return files

        for step, ((e, m, pre), scope, row) in enumerate(zip(items, scopes, ordered), 1):
            key = e["key"]
            card, root, meta = load_material(e)
            record, inv = registry[key], inventory[key]
            demand(step == scope["step"] == e["step"] == pre["step"] == row["step"] and
                   key == pre["key"] == row["id"] == scope["id"] == meta["id"] and
                   e["history_index"] == card["index"] == row["history_index"] and
                   e["original"] == row["task"] == record["task"] and
                   e["delta_sha256"] == meta["code_delta_sha256"] and
                   e["patch_sha256"] == meta["patch_sha256"] and
                   all(e[k] == row[k] == inv[k] == card[k] for k in ("issue", "pre_rev", "next_rev"))
                   and inv["bridge_ready"] and scope["scope_ok"], f"identity {step}")
            demand(m["entry_hash"] == digest(e) and sha(e["prompt"].encode()) == m["task"]
                   and all(m[k] == pre[k] for k in ("card_hash", "task", "judge", "snapshot"))
                   and e["prompt"].startswith(card["title"]) and e["prompt"].endswith(bridge.TASK_SUFFIX)
                   and bool(row["addendum_sha256"]) == e["clarified"], f"task {step}")
            before, after = snapshot(e["pre_rev"]), snapshot(e["next_rev"])
            demand(before == m["visible"] and digest(before) == scope["visible"] == pre["visible"]
                   and len(before) == pre["files"], "visible")
            check = meta["check"]
            job = check["admission"]
            demand(sha(encode(check) + b"\n") == card["field_judge"] == meta["judge"]
                   == record["judge"] == inv["field_judge"] and
                   m["judge"] == bridge._judge_digest(card) == inv["judge"], "judge")
            for f, h in check["harness"].items():
                verified(FIELD / f, h)
            contract = json.loads(verified(root / "hidden/contract.json", check["contract"]))
            demand(contract["vectors"] == job["vectors"] and len(job["vectors"]) == 1, "contract")
            name, versions = version_sources(e)
            test = job["suite"]
            demand([name] == e["source_paths"] and name == f"lib/rules/{job['rule']}.js"
                   and test == "tests/" + name and len(set(versions.values())) == 3, "changes")
            for label, rev, files, rawtest in (
                ("visible", e["pre_rev"], before, verified(root / "visible" / test, meta["visible"][test])),
                ("reference", e["next_rev"], after, verified(root / "hidden" / test, check["suite_sha"]))
            ):
                demand(oid((root / label / name).read_bytes()) == maps[rev][name]
                       and oid(rawtest) == maps[rev][test]
                       and files[name] == sha(versions[label])
                       and files[test] == sha(freeze.project(test, rawtest)[0]), "S/R or suite projection")
            changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
            demand(name in changed and test in changed, "changed rule and test")
            signatures = validate_witness(e, record, card, versions, name, m["judge"])
            vector, = job["vectors"]
            criteria = sorted(set(vector) - {"code", "opts", "env", "module", "features"})
            summary.append(dict(step=step, sample=step in DESIGN, major=card["major"],
                kind=e["stratum"], clarified=e["clarified"], inputs=digest([m["entry_hash"], m["judge"]]),
                rule=sha(job["rule"].encode()), other_changes=len(changed - {test, name}),
                criteria=criteria, expects_clean=vector["count"] == 0, tests=card["runs"],
                contract_in_suite=vector["code"].encode() in rawtest, witness=signatures))
    return summary, len(seen)


if __name__ == "__main__":
    rows, blobs = audit()
    put(HERE / "inventory.jsonl", b"".join(encode(r) + b"\n" for r in rows))
    print("steps:", len(rows), "blobs:", blobs)
    for k in ("criteria", "major", "other_changes", "contract_in_suite"):
        print(k, Counter(str(r[k]) for r in rows))
    print("identical raw records:", sum(a["equal_raw"] for r in rows for a in r["witness"].values()))
