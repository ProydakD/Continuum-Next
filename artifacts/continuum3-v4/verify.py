"""Проверка двух связанных, но независимо поставляемых снимков. Не вызывает API."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import ROOT, RC, BUNDLE, WHEEL, read, require, resolve, sha, verified

PIN = "4034ab883bf86f384cff6ab453f98103f190ba5fe90b4b1a313b28c28ad4edab"
SNAPSHOT = "cf7ec21d7cd3540f85448cb6961fed9465817bca665781b93d3128cf5724a90a"


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def check_local():
    names = set()
    for line in (ROOT / "SHA256SUMS").read_text("utf-8").splitlines():
        expected, name = line.split(None, 1)
        item = ROOT / name
        require(item.resolve().is_relative_to(ROOT) and name not in names and not item.is_symlink(),
                "unexpected local path")
        verified(item, expected)
        names.add(name)
    require({"verify.py", "delivery/research.patch", "audit/audit.json", "tables/effects.json",
             "prereg.json", "README.md", "data/receipts.json"} <= names, "incomplete manifest")
    lock = read(verified(ROOT / "freeze.json", SNAPSHOT))
    roots = read(ROOT / "input-freeze.json")
    for path, key in (("core.json", "core"), ("prereg.json", "prereg_file"),
                      ("delivery/research.patch", "patch"), ("delivery/MANIFEST.json", "delivery"),
                      ("delivery/source.zip", "source"), ("agents-freeze.json", "agents_sha256_at_freeze")):
        verified(ROOT / path, lock[key])
    core = read(ROOT / "core.json")
    verified(RC / "wheel" / WHEEL, core["wheel"])
    verified(RC / "DIFF_FILE.patch", core["patch"])
    source = read(ROOT / "delivery/MANIFEST.json")
    for package in ("research.patch", "source.zip"):
        verified(ROOT / "delivery" / package, source.pop(package))
    with zipfile.ZipFile(ROOT / "delivery/source.zip") as archive:
        require(sorted(archive.namelist()) == sorted(source), "incomplete source")
        for path, expected in source.items():
            require(path.startswith("experiments/continuum3_v4/") and ".." not in Path(path).parts,
                    "source layout")
            require(hashlib.sha256(archive.read(path)).hexdigest() == expected, "source mismatch")
            if (ROOT.parents[1] / "experiments/continuum3_v4").is_dir():
                verified(ROOT.parents[1] / path, expected)
    index = read(verified(ROOT / "assignments.json", roots["assignments_sha256"]))
    plan = read(verified(ROOT / "plan.json", roots["plan_file"]))
    plan_id = plan.pop("plan_sha256")
    prereg = read(ROOT / "prereg.json")
    require(digest(prereg) == PIN == index["prereg"] == lock["pin"] == roots["prereg"], "registration")
    require(digest(plan) == plan_id == roots["plan_sha256"] == index["plan_sha256"], "plan identity")
    require(digest(index) == roots["anchor"]["assignments"] and roots["freeze"] == SNAPSHOT, "index")
    projects = index["projects"]
    require(Counter(x["direction"] for x in projects) == prereg["sizes"] and
            len({x["project"] for x in projects}) == len(projects) == 882, "project identities")
    require(len(plan["slots"]) == len(set(x["slot_id"] for x in plan["slots"])) == 200 and
            len(set((x["project"], x["branch"], x["mirror"]) for x in plan["assignments"])) ==
            len(plan["assignments"]) == 260, "pilot accounting")
    audit = read(ROOT / "audit/audit.json")
    pilot = read(ROOT / "tables/pilot-summary.json")
    report = read(ROOT / "tables/effects.json")
    require(audit["assignments"] == report["assignments"] == digest(index) and
            report["pilot_head"] == audit["receipt_head"] == read(ROOT / "logs/receipts-audit.stdout")["head"]
            and pilot["coverage"]["assignments"] == 260 and len(pilot["projects"]) == 26, "record linkage")
    require(set(audit["trials"]) == {p["project"] for p in projects if p["direction"] != "II"},
            "missing trial")
    team = read(ROOT / "agents.json")
    require(len(team) == len({row["session_id"] for row in team}) == 15 and
            {i["role"] for i in team} == set("F1 F2 F3 QA G O B M L T A X S V1 V2".split()), "team")
    check_reviews(team, lock, audit, prereg)
    check_supplement()
    print("Local records:", len(names), "source members:", len(source),
          "projects:", len(projects), "agents:", len(team), "pilot evaluations:", pilot["coverage"]["assignments"])


def check_reviews(team, lock, audit, prereg):
    requested = {"model": "gpt-6.3-astra", "reasoning_effort": "xhigh", "fork_turns": "none"}
    for row in team:
        require(row["status"] == "complete" and row["requested"] == requested, "unexpected role status")
        verified(ROOT.parents[1] / row["commands"], row["report_sha256"])
        for continuation in row.get("continuations", []):
            require(continuation["session_id"] == row["session_id"], "disconnected continuation")
            if "sha256" in continuation:
                verified(ROOT.parents[1] / continuation["evidence"], continuation["sha256"])
    handoff = read(ROOT / "data/blind-handoff.json")
    require(handoff["core"] == lock["core"] and handoff["source"] == lock["delivery"]
            and handoff["input_lock"] == sha(ROOT / "input-freeze.json") and handoff["original"] == PIN
            and len(handoff["anchors"]) == 856 and handoff["pilot"]["head"] == audit["receipt_head"]
            and len(handoff["pilot"]["receipts"]) == 200, "review inputs")
    replay = read(ROOT / "roles/V1/replay.json")
    alignment = read(ROOT / "roles/V1/alignment.json")
    verified(ROOT / "roles/V1/blind.json", replay["blind"])
    require(alignment["blind_sha256"] == replay["blind"] and alignment["discrepancies_after_alignment"] == 0
            and replay["exit"] == 0 and replay["projects"] == 856 and
            {k: v["matching_results"] for k, v in replay["runs"].items()} ==
            {k: n for k, n in prereg["sizes"].items() if k != "II"}, "review alignment")
    for path in ("roles/V1/blind.json", "roles/V2/results.json"):
        require(sha(ROOT / path) in (ROOT / "logs/sealed-independent.stdout").read_text("utf-8"),
                "independent replay changed")
    for section, items in read(ROOT / "reproduction.json")["identical"].items():
        for name, signature in items.items():
            if (section, name) != ("audit", "pilot.json"):
                verified(ROOT / section / name, signature)
    costs = read(ROOT / "supplements/costs.json")
    receipts = read(ROOT / "logs/receipts-audit.stdout")
    require(costs["pilot_usd_tariff"] == receipts["total_usd"] and
            costs["pilot_tokens_and_attempts"] == receipts["usage"] and
            costs["developer"]["continuations"] == sum(len(r.get("continuations", [])) for r in team),
            "costs or roles")
    for tag in ("sealed-independent", "delivery-all", "documentation-iv", "combined-coverage"):
        require(int((ROOT / "logs" / (tag + ".exit")).read_bytes()) == 0, "missing final check: " + tag)


def check_supplement():
    folder = ROOT / "supplements/iv-identity"
    tx = read(folder / "transaction.json")
    for filename, field in (("BASELINE.py", "pristine"), ("MODIFIED_FILE.py", "modified"),
                            ("matrix.py", "same_input")):
        verified(folder / filename, tx[field])
    require(tx["pristine"] == read(ROOT / "prereg.json")["code"]["adaptation_controls.py"],
            "supplement not based on original")
    verdicts = tx["verdicts"]
    for phase, expected in (("BASELINE", 54), ("INTERIM", 6), ("MODIFIED", 0), ("ROLLBACK", 54),
                            ("reapply-test", 0)):
        result = verdicts[phase]
        for field in ("stdout", "stderr"):
            verified(folder / "logs" / (phase + "." + field), result[field])
        rows = read(folder / "logs" / (phase + ".stdout"))["cases"]
        require(len(rows) == 78 and sum(r["granted"] != r["expected"] for r in rows) == expected
                and expected == result["fail"] and result["code"] == int(expected != 0)
                and result["code"] == int((folder / "logs" / (phase + ".exit")).read_bytes()),
                "incorrect matrix: " + phase)
    require(verdicts["BASELINE"] == verdicts["ROLLBACK"] and verdicts["MODIFIED"] == verdicts["reapply-test"],
            "different behavior after restoring or reapplying")
    checks = read(ROOT / "roles/V2/identity/checks.json")
    require(checks["patch"] == tx["modified"] and checks["original"] == tx["pristine"] and
            len(checks["minimal"]) == 8 and len(checks["extra"]) == 12 and
            all(r["observed_release"] == r["expected_release"] for r in checks["minimal"]) and
            all(r["observed_release"] == r["expected_new_id_and_payment"] for r in checks["extra"]),
            "independent IV test mismatch")


def check_archive(path, record):
    hashes = {}
    total = 0
    with zipfile.ZipFile(path) as z:
        for entry in z.infolist():
            name = entry.filename
            require(name not in hashes and not Path(name).is_absolute() and ".." not in Path(name).parts
                    and not entry.is_dir() and not stat.S_ISLNK(entry.external_attr >> 16),
                    "unexpected archive path")
            with z.open(entry) as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
            total += entry.file_size
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    require(len(hashes) == record["members"] and total == record["original_bytes"]
            and fingerprint == record["member_digest"], "member mismatch: " + path.name)


def records(obj):
    if isinstance(obj, dict):
        if {"name", "bytes", "sha256"} <= obj.keys():
            yield obj
        else:
            for item in obj.values():
                yield from records(item)
    elif isinstance(obj, list):
        for item in obj:
            yield from records(item)


def check_external(archive_dir, deep):
    seen = {}
    for manifest in sorted((ROOT / "data").glob("*.json")):
        for item in records(read(manifest)):
            name = item["name"]
            if name in seen:
                require(seen[name] == item, "two different references: " + name)
                continue
            path = resolve(item, archive_dir)
            require(path.stat().st_size == item["bytes"], "size: " + path.name)
            if deep and "member_digest" in item:
                check_archive(path, item)
            seen[name] = item
    private_file = resolve(read(ROOT / "data/score.json"), archive_dir)
    with zipfile.ZipFile(private_file) as audit:
        raw = audit.read("pilot.json")
        check = read(ROOT / "audit/audit.json")
        require(json.loads(audit.read("audit.json")) == check and digest(json.loads(raw)) == check["score"]
                and len(json.loads(raw)["rows"]) == 260, "private pilot audit")
        require(hashlib.sha256(raw).hexdigest() ==
                read(ROOT / "reproduction.json")["identical"]["audit"]["pilot.json"], "private score")
    if deep:
        handoff = read(ROOT / "data/blind-handoff.json")
        with zipfile.ZipFile(resolve(read(ROOT / "data/receipts.json"), archive_dir)) as receipts:
            members = {"receipts/" + name: checksum for name, checksum in handoff["pilot"]["receipts"].items()}
            members["queue.sqlite3"] = handoff["pilot"]["queue"]
            require(set(receipts.namelist()) == set(members), "unbound response")
            for name, checksum in members.items():
                require(hashlib.sha256(receipts.read(name)).hexdigest() == checksum, "changed response")
        anchors = {}
        for record in read(ROOT / "data/local-primary.json").values():
            with zipfile.ZipFile(resolve(record, archive_dir)) as trials:
                for name in trials.namelist():
                    if name.endswith("/done.json"):
                        require(name not in anchors, "duplicate anchor")
                        anchors[name] = hashlib.sha256(trials.read(name)).hexdigest()
        require(anchors == handoff["anchors"], "trial anchors differ from independent handoff")
    require(len(seen) == 29, "unexpected external inventory")
    print("Linked files:", len(seen), "bytes:", sum(i["bytes"] for i in seen.values()),
          "member verification:", deep)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archives", type=Path, default=Path(os.environ.get("LOCALAPPDATA", ".")) / BUNDLE)
    cli.add_argument("--external", action="store_true", help="verify the data/*.json references")
    cli.add_argument("--deep", action="store_true", help="also read individual ZIP members")
    args = cli.parse_args()
    check_local()
    if args.external or args.deep:
        check_external(args.archives, args.deep)
    print("OK")
