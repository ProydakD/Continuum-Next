"""Verify the checksums, source snapshot, wheel modules and recorded acceptance.
Usage: python -I -B verify.py PATH_TO_RELEASE
"""
import base64
import csv
from email.parser import BytesParser
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import tomllib
from zipfile import ZipFile


def check(ok, where):
    if not ok:
        raise ValueError(f"mismatch: {where}")


def digest(blob):
    return sha256(blob).hexdigest()


def manifest(blob, names, read):
    listed = set()
    for line in blob.decode().splitlines():
        expected, name = line.split("  ", 1)
        check(name in names and name not in listed, name)
        check(digest(read(name)) == expected, name)
        listed.add(name)
    check(listed == set(names) - {"SHA256SUMS"}, "file list")


def acceptance(archive, reader):
    for source in ("source-py313", "wheel-py311", "linux/fixed"):
        data = json.loads(archive.read(f"runs/{source}/summary.json"))
        check(data["client"] == reader and data["mode"] == "fixed", source)
        check(data["all_six"] and data["expected_outcome"], source)
        check(set(data["results"]) == {f"F{i}" for i in range(1, 7)}, source)
        for group, row in data["results"].items():
            check(row["fixed"] and row["status"] == "passed", group)
            check(row["sha256"] == digest(archive.read("kit/checks/" + row["script"])), group)
    for folder, mode, status in (("baseline", "baseline", "reproduced"), ("before", "fixed", "mismatch")):
        data = json.loads(archive.read("reference/" + folder + "/summary.json"))
        check(data["client"] == "2.13.0" and data["mode"] == mode and data["all_six"], folder)
        check(data["expected_outcome"] == (mode == "baseline"), folder)
        check(set(data["results"]) == {f"F{i}" for i in range(1, 7)}, folder)
        for group, row in data["results"].items():
            check(not row["fixed"] and row["status"] == status, group)
            check(row["sha256"] == digest(archive.read("kit/checks/" + row["script"])), group)
    check(json.loads(archive.read("runs/regress-2.13.0.log.json"))["returncode"] == 1, "original regressions")
    counts = set()
    for source in ("unit-py311", "unit-py313", "linux/unit"):
        log = archive.read(f"runs/{source}.log").decode("utf-8")
        skips = 3 if source == "linux/unit" else 2
        check(f"OK (skipped={skips})" in log, source)
        check(log.count("... skipped") == skips, source)
        counts.add(int(re.search(r"^Ran (\d+) tests", log, re.M)[1]))
    check(counts == {940}, "test count")
    for run, count in (("regress-" + reader, 72), ("interop-interop", 1)):
        log = archive.read(f"runs/{run}.log").decode()
        check(f"Ran {count} test" in log and re.search(r"^OK\r?$", log, re.M), run)
    for run in ("unit-py311", "unit-py313", "source-py313", "wheel-py311", "interop-interop",
                "control", "pilots-py313", "build", "regress-" + reader):
        check(json.loads(archive.read(f"runs/{run}.log.json"))["returncode"] == 0, run)
    pilots = json.loads(archive.read("runs/pilots/results.json"))
    check(len(pilots) == 9 and not any(pilots.values()), "pilots")
    linux = json.loads(archive.read("runs/linux/results.json"))
    check(all(row["code"] == 0 for row in linux), "Linux exit codes")
    return counts.pop()


def independent(reports, info):
    suffix = "patch-" + info["source"][:8]

    def read(name):
        return json.loads(reports.read(name))

    prefix = "07/" + suffix + "/"
    bundle = read(prefix + "distribution.json")
    for field in ("version", "source", "wheel_sha256", "source_sha256", "patch_sha256"):
        check(bundle[field] == info[field], "07 " + field)
    for name, count in (("patch.json", 642), ("direct-r1.json", 174)):
        result = read(prefix + name)
        check(result["version"] == info["version"] and not result["failures"], name)
        check(result["summary"] == {"checks": count, "failed": 0, "code": 0}, name)
    for test, field, count in (("patch", "cases", 88), ("one-patch", "tests", 16)):
        controls = read(prefix + f"corrections/{test}.json")
        check(controls["summary"][field] == len(controls["cases"]) == count, test)
        check(controls["summary"]["failed"] == controls["summary"]["code"] == 0, test)
    for name in ("spacing", "primitives"):
        result = read(prefix + name + ".json")
        failed = [case for case in result["cases"] if not case["passed"]]
        check(result["code"] == (1 if failed else 0), name + " exit")
        if name == "spacing":
            check(len(result["cases"]) == 7 and not failed, name)
        else:
            check(len(result["cases"]) == 45 and len(failed) == 2, name)
            check(all(case["group"] == "accept" and not any(r["use"] for r in case["observations"].values())
                      for case in failed), "saved-value abstentions")
    print("Additional checks of assertion syntax: 43/45, exit 1, two documented abstentions")
    result = read(f"08/{suffix}/review08-2.13.1.json")
    check(result["exit"] == 0 and not result["failed"] and len(result["checks"]) == 121, "08")
    check(all(r["passed"] for r in result["checks"]), "F4-F6")
    focused = read(f"08/{suffix}/focus-{info['source'][:8]}-repeat.json")
    check(focused["exit"] == 0 and not focused["failed"] and len(focused["checks"]) == 16, "focus profiles")
    old = read(f"09/{suffix}/matrix.json")["artifacts"]["2.13.1"]["modules_sha256"]
    for name, count in (("matrix", 17), ("wheel-matrix", 17), ("projection", 12)):
        result = read(f"09/{suffix}/{name}.json")
        check(not result["errors"] and result["exit_code"] == 0 and len(result["runs"]) == count, name)
        check(all(run["exit_code"] == 0 for run in result["runs"]), name)
        focus = result["artifacts"]["v10" if name == "projection" else "2.13.1"]
        check(focus["modules_sha256"] == old, name)
        if name == "wheel-matrix":
            check(focus["wheel_sha256"] == info["wheel_sha256"], name)
    for py in ("py311", "py313"):
        base = f"17/distribution-2131g/run-2131g-{py}/"
        focused = read(base + "focused-sources.json")
        check(focused["exit_code"] == focused["skipped"] == 0 and focused["run"] == 6, "focused " + py)
        check(focused["wheel_sha256"] == info["wheel_sha256"] and focused["cursor"] == "search-page/2.3", py)
        for name, count in (("distribution", 13), ("upgrade", 35)):
            result = read(base + name + ".json")
            check(result["exit_code"] == 0 and len(result["commands"]) == count, name)
            check(all(row["exit_code"] == 0 for row in result["commands"]), name)
            if name == "distribution":
                check(result["wheel"]["sha256"] == info["wheel_sha256"], name)
            else:
                check(result["index_marker"].endswith(":v10"), name)
        for profile, count in (("fixed", 29), ("auto", 37)):
            messages = read(base + "mcp-" + profile + ".json")
            tools = [item["name"] for page in messages["tools/list"] for item in page["result"]["tools"]]
            check(len(tools) == len(set(tools)) == count, py + " " + profile)
            check(len(messages["tools/call"]) == (6 if profile == "fixed" else 8), "stdio")

    prefix = "18/" + suffix + "/"
    identity = read(prefix + "source-check.json")
    check(identity["source"] == info["source"] and identity["wheel_sha256"] == info["wheel_sha256"], "18")
    for version in ("311", "313"):
        boundary = read(prefix + f"extra/addresses-{version}.json")
        check(boundary["digest"] == info["wheel_sha256"] and len(boundary["cases"]) == 54, version)
        check(all(c["ok"] and c["same_scan"] and c["same_pages"] for c in boundary["cases"]), "addresses")
        check(all(row["code"] == 0 for row in read(prefix + f"extra/cursor-{version}.json")["commands"]), "cursor")
        for category, count in (("path", 78), ("split", 8)):
            raw = read(prefix + f"extra/{category}-patch-{version}.json")
            check(raw["digest"] == info["wheel_sha256"] and raw["audit_unchanged"], category)
            probes = [case for group in raw["groups"].values() for case in group]
            check(len(probes) == count and all(c["same_pages"] and c["same_scan"] for c in probes), category)
            if category == "path":
                check(sum(len(c["pages"]) for c in probes) == 129, "focus pages")
                for case in probes:
                    chosen = {card["id"] for card in case["context"]
                              if any(row["action"] == "use" for row in card["claims"])}
                    check(chosen == set(case["expected"]) and not case["old_text"], case["name"])
    focus = read(prefix + "focus.json")[info["source"][:8]]
    check(not focus["focus"]["discrepancies"] and not focus["split"]["discrepancies"], "focus context")
    counts = read(prefix + "counts.json")
    for name, count in (("edge_matrix", 504), ("relations", 376), ("calls", 136), ("statements", 16),
                        ("conflict", 12), ("warning", 32), ("budget", 106), ("owners", 28)):
        row = counts[name]
        check(row["requests"] == count, name)
        raw = read(prefix + name + "-313.json")
        check((raw.get("wheel") or raw.get("sha256") or raw.get("digest")) == info["wheel_sha256"], name)
        cases = raw["cases"]
        if name in {"calls", "relations"}:
            cases = [request for case in cases for request in case["requests"]]
        check(len(cases) == count, name)
        if name == "warning":
            check(all(r["warning"] and not r["exposed"] for r in cases), name)
        else:
            check(all(r["passed"] for r in cases), name)
    for name, row in counts.items():
        check(not any(v for k, v in row.items() if k not in {"requests", "no_full_name"}), name)
    original = read("onnx/patch7/2.13.0.json")
    current = read("onnx/patch7/2.13.1.json")
    check(original["input_sha256"] == current["input_sha256"] and original["audit"] == current["audit"], "ONNX input")
    check(original["correct"] == 32 and current["correct"] == len(current["cases"]) == 39, "ONNX")
    check(all(r["passed"] and r["full_scan_equal"] for r in current["cases"]), "ONNX scan")


folder = Path(sys.argv[1]).resolve()
files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
manifest((folder / "SHA256SUMS").read_bytes(), files, lambda name: (folder / name).read_bytes())
with ZipFile(folder / "verification.zip") as reports:
    check(reports.testzip() is None, "verification.zip")
    names = reports.namelist()
    check(len(set(names)) == len(names), "reports")
    manifest(reports.read("SHA256SUMS"), names, reports.read)
    info = json.loads(reports.read("release/build.json"))
    rebuilt = json.loads(reports.read("rebuild/build.json"))
    for field in ("version", "source", "wheel_sha256", "patch_sha256", "source_sha256"):
        check(info[field] == rebuilt[field], "rebuild " + field)
    wheel = folder / "wheel" / info["wheel"]
    check(digest(wheel.read_bytes()) == info["wheel_sha256"], "wheel")
    source = reports.read("release/source.zip")
    check(digest(source) == info["source_sha256"], "source")
    check(digest(reports.read("release/source.patch")) == info["patch_sha256"], "patch")
    with ZipFile(io.BytesIO(source)) as code:
        check(code.comment.decode() == info["source"], "Git revision")
        check(tomllib.loads(code.read("pyproject.toml").decode())["project"]["version"] == info["version"],
              "metadata")
        modules = {path: digest(code.read(path)) for path in code.namelist()
                   if path.startswith("continuum_next/") and path.endswith(".py")}
    check(modules == info["source_modules"], "sources")
    with ZipFile(wheel) as package:
        entries = package.namelist()
        record, = (n for n in entries if n.endswith(".dist-info/RECORD"))
        meta, = (n for n in entries if n.endswith(".dist-info/METADATA"))
        check(BytesParser().parsebytes(package.read(meta))["Version"] == info["version"], "METADATA")
        rows = list(csv.reader(io.StringIO(package.read(record).decode())))
        check(sorted(row[0] for row in rows) == sorted(entries), "RECORD file list")
        check(len(entries) == len(set(entries)) == info["record"], "wheel entries")
        for name, fingerprint, size in rows:
            if name == record:
                check(not fingerprint and not size, name)
                continue
            content = package.read(name)
            actual = base64.urlsafe_b64encode(sha256(content).digest()).decode().rstrip("=")
            check(str(len(content)) == size and fingerprint == "sha256=" + actual, name)
        check(modules == {p: digest(package.read(p)) for p in entries
                          if p.startswith("continuum_next/") and p.endswith(".py")}, "installed modules")
    replay = json.loads(reports.read("runs/replay-source.log"))
    check(replay["exit_code"] == json.loads(reports.read("runs/replay-source.log.json"))["returncode"] == 0,
          "source replay")
    for key in ("base", "source", "patch_sha256"):
        check(replay[key] == info[key], "source replay " + key)
    check(replay["after"] == len(replay["sha256"]) > 0, "source replay count")
    for name in set(replay["sha256"]) & set(modules):
        check(replay["sha256"][name] == modules[name], name)
    number = acceptance(reports, info["version"])
    independent(reports, info)
    print(f"{info['version']}  {info['source']}  {info['wheel_sha256']}")
    print(f"{len(modules)} modules, {len(rows)} RECORD entries, {len(names)} verification files")
    print(f"{number} tests discovered in each run, 3 complete F1–F6 reports, 9 pilots, independent runs and ONNX")
