"""Автономно пересчитать поставку. Нет доступа к сети, API, закрытым материалам или профилям."""
from collections import Counter
import gzip
from hashlib import file_digest, sha256
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "cn-261"
ROOT = HERE.parents[1]
P3, P4, P5 = (HERE / name for name in ("trials", "auctiongate", "sessions"))
DEV = HERE / "development"
D2 = HERE / "d2"
CANDIDATE = "fd78857f7297ff23bdaa55fc8c87f808943b4770ac4708d4c46450b4b1176262"
P5_PLAN = "8280067904f2632cfb2598e1fe1fe7749b6d1f1ac2fdb231ff8fb302e3a461e5"
DEV_PLAN = "be29bbfad30e4b732e07fc4e8a5f12795935d8f99ca8faa5e826c32eb6660c56"


def read(path):
    return json.loads(path.read_bytes())


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run(*args, module=False):
    flags = ["-S", "-E", "-s"] if module else ["-I", "-S"]
    cmd = [sys.executable, "-B", "-X", "utf8", *flags, *args]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True)
    if p.returncode:
        raise RuntimeError(f"{cmd}: exit={p.returncode}\n{p.stdout.decode()}\n{p.stderr.decode()}")
    return p.stdout


def verify_files(folder):
    listed = set()
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        value, name = line.split("  ", 1)
        p = folder / name
        assert p.resolve().is_relative_to(folder) and name not in listed and checksum(p) == value, name
        listed.add(name)
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*")
               if p.is_file() and "__pycache__" not in p.parts and p != folder / "SHA256SUMS"}
    assert present == listed, sorted(present ^ listed)
    print(folder.name, len(listed), "files verified", flush=True)


def verify_commands(folder):
    items = list(map(json.loads, (folder / "commands.jsonl").read_bytes().splitlines()))
    assert items and len({row["id"] for row in items}) == len(items)
    for row in items:
        assert row["code"] == 0, row["id"]
        for channel in ("stdout", "stderr"):
            logfile = folder / (row["id"] + "." + channel)
            if logfile.exists():  # binary SHA recorded before newline normalization
                raw = logfile.read_bytes()
                assert row[channel] in {sha256(raw).hexdigest(),
                                        sha256(raw.replace(b"\n", b"\r\n")).hexdigest()}, logfile
    return len(items)


def test_matrix(folder, tag, n):
    check = folder / "checks" / tag
    suite, executed = set(), set()
    for platform in ("windows", "ubuntu"):
        for path in sorted((check / platform).glob("*.stderr")):
            text = path.read_text(encoding="utf-8")
            total = re.search(r"^Ran (\d+) tests? in ", text, re.M)
            if not total:
                continue
            assert re.search(r"^OK(?: \(skipped=\d+\))?\s*\Z", text, re.M), path
            ids = re.findall(r"^test_\S+ \((test_\S+?)\) \.\.\. (.*)$", text, re.M)
            assert len(ids) == len(dict(ids)) == int(total[1]), path
            skipped = sum(msg.startswith("skipped ") for _, msg in ids)
            assert not skipped or f"(skipped={skipped})" in text, path
            if path.name in ("tests.stderr", "full.stderr"):
                current = set(dict(ids))
                assert len(current) == n and (not suite or suite == current)
                suite = current
            executed.update(key for key, msg in ids if not msg.startswith("skipped "))
    assert executed == suite, sorted(suite ^ executed)
    count = verify_commands(check / "windows")
    print(tag, "distinct tests passed at least once", len(executed), "Windows commands", count, flush=True)
    return suite


def integration():
    snapshot = read(HERE / "candidate270.snapshot.json")
    assert snapshot["sha256"] == CANDIDATE
    assert sha256(json.dumps(snapshot["files"], ensure_ascii=False, sort_keys=True).encode()).hexdigest() == CANDIDATE
    # Do not silently use newer code to interpret registered raw results.
    for path, digest in snapshot["files"].items():
        if path.startswith(("continuum_next/", "experiments/cn_trials/", "experiments/cn_sessions/",
                            "experiments/cn_local_pilot/", "experiments/cn_experience/", "tests/test_270_")):
            assert checksum(ROOT / path) == digest, path
    assert (OLD / "fix261.snapshot.json").read_bytes() == (HERE / "fix261.snapshot.json").read_bytes()
    assert checksum(OLD / "MODIFIED_FILE.zip") == checksum(HERE / "BASELINE.zip")
    for folder in (OLD, HERE):
        print(run(OLD / "recount.py", folder).decode().replace("\r\n", "\n").strip(), flush=True)
    original = test_matrix(OLD, "fix261", 651)
    after = test_matrix(HERE, "candidate270", 716)
    assert original < after and all(s.startswith("test_270_") for s in after - original)
    win = HERE / "checks/candidate270/windows"
    for name in ("prior261-baseline", "prior261-verify", "prior261-rollback"):
        result = read(win / (name + ".stdout"))
        assert result["checks"] == read(win / "prior261-baseline.stdout")["checks"]
        assert result["unchanged"]
    for log, n in [("b1-regression", 572), ("b1-upgrade", 65)]:
        results = read(win / (log + ".json"))
        assert len(results["checks"]) == n and all(r["ok"] for r in results["checks"])
        assert results["summary"] == {"total": n, "failed": 0}
    history = read(HERE / "compatibility.json")
    assert history["comparisons"] == 1280 and history["differences"] == [] and len(set(history["digests"])) == 1
    demo = json.loads((win / "doc-session.stdout").read_bytes().splitlines()[0])
    assert demo["current_unchanged"] and demo["empty"] != demo["with_history"]
    assert demo["reason"] == "direct_observation_required" and demo["verified"] is False
    assert demo["premature_finish"] == "blocked" and demo["completion"] == "verified"
    assert b"planning snapshot changed" in (win / "doc-session.stderr").read_bytes()
    for dest in ("d1", "d2"):
        assert checksum(HERE / dest / "plan.json") == checksum(HERE / "protocol" / (dest + "-plan.json"))
    d1 = read(HERE / "d1/evidence.json")
    assert d1["snapshot"] == CANDIDATE and d1["wheel"] == read(HERE / "wheel.json")["sha256"]
    assert d1["plan"] == checksum(HERE / "d1/plan.json") and d1["driver"] == checksum(HERE / "d1/acceptance.py")
    assert len(d1["checks"]) == 321 and all(r["ok"] for r in d1["checks"])
    bare = read(HERE / "checks/bare-313.json")
    assert bare["snapshot"] == CANDIDATE and bare["wheel"] == d1["wheel"]
    assert bare["passed"] == 27 and all(cmd["exit"] == 0 for cmd in bare["commands"])
    grid = read(HERE / "checks/domain-grid.json")
    assert json.loads(run(HERE / "domain_grid.py")) == grid
    print("F4 supplementary grid:", [r["schemas_with_differences"] for r in grid], "schemas with differences")
    guards = read(HERE / "checks/guard-grid.json")
    assert json.loads(run(HERE / "guard_grid.py")) == guards and not guards["differences"]
    print("P2 guard combinations:", guards["total"], "direct advice:", guards["reasons"]["direct_observation_required"])
    print("B1 572+65, D1 321; compatibility 1280; registered execution commands:",
          verify_commands(HERE / "protocol/execution"), flush=True)


def repetition():
    logs = HERE / "checks/cold"
    receipt = read(logs / "commands.json")
    assert receipt["code"] == 0 and checksum(HERE / "RESUME.md") == receipt["guide_sha256"]

    def unpack(name, expected):
        body = gzip.decompress((logs / (name + ".gz")).read_bytes())
        assert sha256(body).hexdigest() == expected
        return body.decode("utf-8-sig").replace("\r\n", "\n")

    script = unpack("verify-repeat.ps1", receipt["script_sha256"])
    out = unpack("run.stdout", receipt["stdout"]["sha256"])
    err = unpack("run.stderr", receipt["stderr"]["sha256"])
    checks = re.findall(r"^exit (\d+) L(\d+)$", out, re.M)
    assert [dict(line=int(line), exit=int(code)) for code, line in checks] == receipt["ordered_checks"]
    assert len(checks) == 56 and out.splitlines()[-1].startswith("Verified ")
    assert all(code == "0" and "Check-Exit" in script.splitlines()[int(line) - 1] for code, line in checks)
    suites = re.findall(r"^Ran (\d+) tests in ([0-9.]+)s\n\nOK \(skipped=(\d+)\)", err, re.M)
    assert [dict(total=int(n), seconds=float(t), skipped=int(s)) for n, t, s in suites] == receipt["runs"]
    assert [int(n) for n, _, _ in suites] == [613, 651, 716]
    same = read(HERE / "checks/commands-repeat.json")
    assert same["d1"] == 321 and same["no_new_reader_sessions"] and same["p4"]["identical"] == 32
    assert same["d1_receipt"] in out
    for series, folder, n in (("development", DEV / "trials", 1200), ("holdout", P3, 72000)):
        audit = same[series]
        assert audit["identical"] == n and audit["plan"] == read(folder / "manifest.json")["plan_hash"]
        assert all(value in out for value in audit["second_receipt"].values())
    p4 = read(P4 / "metrics.json")
    assert p4["pairs"] == same["p4"]["pairs"]
    for key, values in same["p4"]["repeated_counts"].items():
        assert all(p4["strategies"][key][k] == v for k, v in values.items())
    print("RESUME rerun:", len(checks), "commands, suites 613/651/716; no new readers", flush=True)


def p3_recount(folder, scratch, name):
    out, report = scratch / f"{name}.json", scratch / f"{name}.md"
    run("-m", "experiments.cn_trials.metrics", folder, "--out", out, "--report", report, module=True)
    assert checksum(out) == checksum(folder / "metrics.json")
    assert checksum(report) == checksum(folder / "report.md")
    print(name, "assignments", read(out)["assignments"], "metrics and report identical", flush=True)


def local_recount(folder, scratch, module, *args):
    dest = scratch / module
    shutil.copytree(folder, dest, ignore=shutil.ignore_patterns("metrics.json", "REPORT.md"))
    run("-m", "experiments." + module, "recount", dest, *args, module=True)
    for name in ("metrics.json", "REPORT.md"):
        assert checksum(dest / name) == checksum(folder / name), (module, name)
    print(module, "metrics and report identical", flush=True)


def development(scratch):
    public = scratch / "old-native"
    shutil.copytree(DEV / "native", public, ignore=shutil.ignore_patterns("metrics.json", "REPORT.md"))
    spec = importlib.util.spec_from_file_location("experiments.cn_sessions.native_recount", DEV / "native_recount.py")
    old = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT))
    spec.loader.exec_module(old)
    old.recount(public, expected_sha=DEV_PLAN)
    for name in ("metrics.json", "REPORT.md"):
        assert checksum(public / name) == checksum(DEV / "native" / name)
    source = DEV / "trials"
    dev = scratch / "development"
    dev.mkdir()
    for path in source.iterdir():
        if path.suffix == ".gz":
            (dev / path.stem).write_bytes(gzip.decompress(path.read_bytes()))
        else:
            shutil.copyfile(path, dev / path.name)
    reg = read(HERE / "protocol/training-registration.json")
    assert reg["candidate"] == CANDIDATE
    assert all(checksum(dev / name) == digest for name, digest in reg["plan"].items())
    return dev


def independent(scratch, dev):
    assert run(HERE / "cost_paths.py").replace(b"\r\n", b"\n") == (HERE / "COSTS.md").read_bytes()
    output = read(HERE / "source-review.json")
    assert json.loads(run(HERE / "source_review.py")) == output
    print("Recreated P3 inputs, source events and probes:", sum(output["holdout"]["probes"].values()), flush=True)
    for key, public in [("p3", P3), ("p4", P4), ("p5", P5)]:
        path = scratch / (key + "-new.json")
        run(D2 / "recount.py", public, "--registration", HERE / "protocol" / f"{key}-registration.json",
            "--out", path)
        assert checksum(path) == checksum(D2 / (key + "-first.json")), key
        record = read(path)
        assert not record["errors"] and record["candidate_anchor"] == CANDIDATE
        print("D2", key, record["coverage"], flush=True)
    controls = scratch / "d2-tools"
    controls.mkdir()
    for name in ("recount.py", "controls.py"):
        shutil.copyfile(D2 / name, controls / name)
    checks = json.loads(run(controls / "controls.py", dev))
    assert checks == read(D2 / "controls.json") and len(checks["cases"]) == 12
    supplement = json.loads(run(D2 / "supplement.py", P3, P4, P4 / "normalized-review.json"))
    assert supplement == read(D2 / "supplement.json")
    compare = json.loads(run(D2 / "compare.py", P3, P4, P5))
    assert compare == read(D2 / "compare.json") and not compare["errors"]
    print("D2 matched fields:", sum(compare["comparisons"].values()), "negative controls:", len(checks["cases"]))


def compare_repeat(scratch):
    d3 = HERE / "d3"
    repeat = d3 / "public"
    registered = read(d3 / "sealed-before-run.json")
    assert checksum(d3 / "preregistration.json") == registered["preregistration_sha256"]
    assert read(d3 / "preregistration.json")["snapshot"]["sha256"] == CANDIDATE
    for path in ("assignments.json", "manifest.json", "plan.json"):
        assert checksum(repeat / path) == registered["public"][path] == checksum(P4 / path)
    final = read(d3 / "sealed-after-resume.json")
    assert final["resume_equals_recount"] and final["public"] == read(d3 / "sealed-after-recount.json")["public"]
    assert all(checksum(repeat / file) == value for file, value in final["public"].items())
    local_recount(repeat, scratch / "d3", "cn_local_pilot")
    for file, varying in [("trials.jsonl", {"timing_ns", "elapsed_ns", "planner_snapshot"}),
                          ("judges.jsonl", {"trial"})]:
        one = list(map(json.loads, (P4 / file).read_bytes().splitlines()))
        two = list(map(json.loads, (repeat / file).read_bytes().splitlines()))
        assert len(one) == len(two) == 32
        for x, y in zip(one, two, strict=True):
            assert x.keys() == y.keys() and all(x[k] == y[k] for k in x.keys() - varying)
    print("D3 32/32 same assignments, decisions, measurements and verdicts", flush=True)


def reader_assignments():
    participants = read(HERE / "agents.json")
    all_agents = read(OLD / "agents.json") + participants
    assert len(participants) == 36 and len(all_agents) == len({row["run_id"] for row in all_agents}) == 40
    for row in all_agents:
        assert row["requested"] == dict(model="gpt-6.3-astra", reasoning_effort="xhigh", fork_turns="none")
        assert row["confirmed"] == dict(model="unknown", reasoning_effort="unknown")
    for folder, role in [(DEV / "native", "P5 training"), (P5, "P5 reader")]:
        expected = [r["snapshot"] for r in participants if r["role"] == role]
        rows = read(folder / "assignments.json")
        assert [(r["assignment"], r["input_sha"], r["snapshot_sha"]) for r in expected] == [
            (r["id"], r["input_sha"], r["snapshot_sha"]) for r in rows]
        assert all(r["plan_sha"] == read(folder / "manifest.json")["plan_sha"] for r in expected)
    judgments = list(map(json.loads, (P5 / "judgments.jsonl").read_bytes().splitlines()))
    assert not any(j["wrong_accept"] or j["stale_used"] for j in judgments)
    trials = list(map(json.loads, (P5 / "trials.jsonl").read_bytes().splitlines()))
    assert len(trials) == len(judgments) == 24 and sum(t["calls"] for t in trials) == 72
    assert Counter(t["strategy"] for t in trials if t["advice_diverged"]) == {"S0": 3}
    repeat = read(HERE / "session-review.json")
    assert repeat["plan"] == P5_PLAN and repeat["rejudged"] == 24 and repeat["matching_commands"] == 72
    assert repeat["correct_actions"] == sum(j["correct"] for j in judgments)
    assert repeat["accepted"] == sum(j["accepted"] for j in judgments)
    spec = importlib.util.spec_from_file_location("session_review", HERE / "session_review.py")
    review = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(review)
    review.schedule(read(P5 / "plan.json"))


def main():
    if not __debug__:
        raise SystemExit("Assertions required")
    for folder in (OLD, HERE):
        verify_files(folder)
    integration()
    repetition()
    reader_assignments()
    with tempfile.TemporaryDirectory(prefix="cn-recount-") as work:
        scratch = Path(work)
        dev = development(scratch)
        local_recount(P4, scratch, "cn_local_pilot")
        compare_repeat(scratch)
        local_recount(P5, scratch, "cn_sessions", "--plan-sha", P5_PLAN)
        p3_recount(DEV / "trials", scratch, "development-p3")
        p3_recount(P3, scratch, "holdout")
        independent(scratch, dev)
    print("OK. No sessions or private trials repeated; no database required.")


if __name__ == "__main__":
    main()
