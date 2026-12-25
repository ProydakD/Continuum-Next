"""Автономная проверка кандидата на отдельном git archive. Параметры см. REPORT.md."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile


Q = Path(__file__).resolve().parent
W = Q.parent
K = W.parent / "CN272-T5"
RC, EXPECTED, LABEL, MODE = sys.argv[1:]
D = W / RC / "deliver"
ROOT = Q / LABEL
ROOT.resolve().relative_to(Q)
ROOT.mkdir(exist_ok=True)
LOG = ROOT / "logs"
LOG.mkdir(exist_ok=True)
SRC = ROOT / "s"
TREE = ROOT / "tree"
WHEEL = D / "wheel/continuum_next-2.7.2-py3-none-any.whl"
OLD = SRC / "artifacts/cn-271/accepted/wheel/continuum_next-2.7.1-py3-none-any.whl"
PREVIOUS = "b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136"
HEAD = "c67462d3e02ca9efed7d9715e5b045335ae43884"
PY = [sys.executable, "-B", "-X", "utf8"]
ISO = [sys.executable, "-I", "-S", "-B", "-X", "utf8"]
ENV = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC",
                                  "SYSTEMDRIVE", "NUMBER_OF_PROCESSORS") if k in os.environ}
for key in ("TMP", "TEMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMPDIR"):
    tmp = ROOT / ("temp" if key in ("TEMP", "TMP", "TMPDIR") else "home")
    tmp.mkdir(exist_ok=True)
    ENV[key] = str(tmp)
ENV.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1",
           PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
           GIT_CEILING_DIRECTORIES=str(ROOT), GIT_CONFIG_NOSYSTEM="1",
           PIP_CONFIG_FILE=os.devnull, SOURCE_DATE_EPOCH="1798156800")


def save(name, value):
    (LOG / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8", newline="\n")


def run(name, *cmd, cwd=ROOT, status=0):
    args = list(map(str, cmd))
    print("RUN", name, flush=True)
    start = time.time()
    with (LOG / f"{name}.stdout").open("xb") as out, (LOG / f"{name}.stderr").open("xb") as err:
        result = subprocess.run(args, cwd=cwd, env=ENV, stdout=out, stderr=err)
    save(name, {"argv": args, "cwd": str(cwd), "exit": result.returncode, "expected": status,
                "start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start)), "sec": time.time() - start})
    print("EXIT", name, result.returncode, flush=True)
    if result.returncode != status:
        raise RuntimeError(f"{name}: {result.returncode} != {status}")
    return (LOG / f"{name}.stdout").read_bytes()


def sha(content):
    return hashlib.sha256(content).hexdigest()


def digest(path):
    return sha(path.read_bytes())


def manifest(directory):
    return {p.relative_to(directory).as_posix(): digest(p) for p in directory.rglob("*") if p.is_file()}


def check(name, root, stage, status=0):
    result = json.loads(run(name, *ISO, K / "tools/check_272.py", "--repo", root, "--stage", stage, status=status))
    assert len(result["cases"]) == 14
    assert result["version"] == ("2.7.1" if stage == "before" or status else "2.7.2")
    assert sum(r["ok"] for r in result["cases"].values()) == (7 if status else 14)
    if status:
        assert result["errors"][0] == "version mismatch" and len(result["errors"]) == 8
    else:
        assert result["ok"] and not result["errors"]


def patch():
    assert not SRC.exists()
    info = json.loads((D / "files.json").read_bytes())
    assert info["base"] == HEAD
    assert digest(W / "base.zip") == "49662cc8db89d92e5b1477438e7105e8046a09213a977e2ea53a9a025a5aa393"
    assert info["base_zip"] == digest(D / "BASELINE.zip")
    assert digest(D / "DIFF_FILE.patch") == info["patch"]
    assert digest(D / "MODIFIED_FILE.zip") == info["modified_zip"]
    with ZipFile(W / "base.zip") as base:
        assert base.comment.decode() == HEAD
        assert not any(Path(n).name == ".env" for n in base.namelist())
        base.extractall(SRC)
    pristine = manifest(SRC)
    with ZipFile(D / "BASELINE.zip") as archive:
        subset = {n: sha(archive.read(n)) for n in archive.namelist() if not n.endswith("/")}
        assert all(pristine[n] == digest_ for n, digest_ in subset.items())
    assert digest(OLD) == PREVIOUS
    check("before", SRC, "before")
    check("negative", SRC, "after", 1)
    git = ["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error-all"]
    diff = D / "DIFF_FILE.patch"
    run("check", *git, "--check", diff, cwd=SRC)
    run("apply", *git, diff, cwd=SRC)
    changed = manifest(SRC)
    actual = {name: {"new": changed.get(name), "old": pristine.get(name)}
              for name in sorted(set(pristine) | set(changed)) if pristine.get(name) != changed.get(name)}
    assert actual == info["files"]
    with ZipFile(D / "MODIFIED_FILE.zip") as archive:
        updated = {n: sha(archive.read(n)) for n in archive.namelist() if not n.endswith("/")}
        assert set(updated) == set(subset) | set(actual)
        assert all(changed[n] == digest_ for n, digest_ in updated.items())
    sh = Path(shutil.which("git")).parents[1] / "bin/sh.exe"
    copy = ROOT / "copy.zip"
    shutil.copyfile(D / "MODIFIED_FILE.zip", copy)
    run("rollback_zip", sh, (D / "ROLLBACK.sh").as_posix(), copy.as_posix())
    assert digest(copy) == info["base_zip"]
    run("rollback", sh, (D / "ROLLBACK.sh").as_posix(), SRC.as_posix())
    assert manifest(SRC) == pristine
    check("restored", SRC, "before")
    run("reapply", *git, diff, cwd=SRC)
    assert manifest(SRC) == changed
    save("transaction", {"baseline": len(pristine), "patched": len(changed), "restored_exact": True,
                         "reapplied_exact": True, "matched_archive_subset": len(updated), **info})
    check("source", SRC, "after")


def wheel():
    assert not TREE.exists()
    with ZipFile(WHEEL) as package:
        names = package.namelist()
        assert len(names) == len(set(names))
        assert {n: sha(package.read(n)) for n in names} == json.loads((D / "wheel.json").read_bytes())["files"]
        record = "continuum_next-2.7.2.dist-info/RECORD"
        rows = list(csv.reader(io.StringIO(package.read(record).decode())))
        assert sorted(row[0] for row in rows) == sorted(names)
        for path, code, size in rows:
            if path == record:
                assert not code and not size
                continue
            data = package.read(path)
            assert code == "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            assert int(size) == len(data)
        package.extractall(TREE)
    assert manifest(TREE / "continuum_next") == manifest(SRC / "continuum_next")
    assert set(p.name for p in TREE.iterdir()) == {"continuum_next", "continuum_next-2.7.2.dist-info"}
    (TREE / "examples").mkdir()
    shutil.copyfile(SRC / "examples/planning_session.py", TREE / "examples/planning_session.py")
    check("tree", TREE, "after")
    build = ROOT / "build"
    build.mkdir()
    for path in ["pyproject.toml", "LICENSE", "README.md"]:
        shutil.copyfile(SRC / path, build / path)
    shutil.copytree(SRC / "continuum_next", build / "continuum_next")
    run("rebuild", *PY, "-m", "build", "--no-isolation", "--wheel", cwd=build)
    actual = digest(build / "dist" / WHEEL.name)
    save("package", {"wheel": digest(WHEEL), "rebuilt": actual, "files": len(names), "record": len(rows),
                     "modules": len(manifest(TREE / "continuum_next")), "identical_to_source": True})
    assert actual == EXPECTED


def tests():
    run("demo", *PY, "-m", "examples.planning_session", "demo", cwd=SRC)
    run("all", *PY, "-m", "unittest", "discover", "-s", "tests", "-v", cwd=SRC)


def reference():
    command = """import json,sys
sys.path[:0] = sys.argv[1:]
import continuum_next as cn
from test_272_history import comparisons
rows = list(comparisons())
diff = [name for name,expected,actual in rows if expected != actual]
print(json.dumps(dict(package=cn.__file__, count=len(rows), unique=len({r[0] for r in rows}),
                      differences=len(diff), first_difference=diff[:1])))
assert rows and not diff
"""
    run("reference", *ISO, "-c", command, WHEEL, SRC / "tests")


def verify_edges():
    observed = run("edges_checked", *ISO, Q / "edges.py", TREE, K, SRC)
    assert observed == (LOG / "edges.stdout").read_bytes()


def no_meter():
    command = """import json,sys,tempfile
from pathlib import Path
sys.path[:0] = sys.argv[1:]
from continuum_next import Store
from check_272 import reading, evidence, start, compact, TARGET, reject_finish
cases = {}
for project,env in [('v2','stage'),('v1','bench'),('v2','bench'),('git:unresolved','stage')]:
    with tempfile.TemporaryDirectory() as work:
        db = Store(Path(work)/'journal.db', actor='reviewer', strict=True)
        key,old = start(db,'now'),start(db,'past')
        links = [dict(task_id=task,experiment='scan.b',method='read.b',hit=['yes'],miss=['no']) for task in (key,old)]
        policy = dict(workspace='lab',task_id=key,scope='service',**TARGET,bindings=links)
        opposite = evidence(4,False,dict(version=project,conditions=env))
        del opposite['version']
        db.checkpoint_task(old,'Compare','Results',expected_revision=3,release=False,
                           entries=[*reading(3,True,TARGET,'scan.b'),opposite])
        a = db.recommend(key, policy=policy, objective='note_rank', **TARGET)
        cases[project+'/'+env] = compact(a)
        reject_finish(db,key,3)
print(json.dumps(cases))
"""
    run("without_meter", *ISO, "-c", command, WHEEL, K / "tools")


def focus():
    run("focus", *PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_2[67]*.py", "-v", cwd=SRC)


def independent_temp():
    with tempfile.TemporaryDirectory(prefix="qa272-") as outside:
        assert not Path(outside).resolve().is_relative_to(W.parents[1])
        for key in ("TMP", "TEMP", "TMPDIR"):
            ENV[key] = outside
        run("isolated", *PY, "-m", "unittest", "discover", "-s", "tests", "-v", cwd=SRC)


def binding():
    base = ROOT / "prior"
    base.mkdir()
    with ZipFile(W / "base.zip") as archive:
        for n in archive.namelist():
            if n.startswith("continuum_next/") or n == "tests/test_applicability.py":
                archive.extract(n, base)
    with tempfile.TemporaryDirectory(prefix="qa272-binding-") as outside:
        assert not Path(outside).resolve().is_relative_to(W.parents[1])
        for name, status in (("nested", 1), ("external", 0)):
            if not status:
                for key in ("TMP", "TEMP", "TMPDIR"):
                    ENV[key] = outside
            for package, root in (("271", base), ("272", SRC)):
                prefix = name + package
                run(prefix + "_locate", *PY, "-c",
                    "from continuum_next.projects import locate; from tempfile import gettempdir; "
                    "from pathlib import Path; print(locate(Path(gettempdir())).kind)", cwd=root)
                run(prefix, *PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_applicability.py",
                    "-k", "test_strict_binding_no_watch", "-v", cwd=root, status=status)


def nested_controls():
    # Повторить все отказы первой попытки на старом клиенте, не исключая ни один из чистого прогона.
    def failed(log):
        body = (LOG / (log + ".stderr")).read_text(encoding="utf-8")
        return {key: state for state, key in re.findall(
            r"^(FAIL|ERROR): \w+ \(([A-Za-z0-9_.]+)\)", body, re.M)}

    assert (LOG / "all.json").exists()
    original = failed("all")
    assert original
    with ZipFile(W / "base.zip") as archive:
        for n in archive.namelist():
            path = ROOT / "prior" / n
            if n.startswith(("tests/", "examples/")) and not path.exists():
                archive.extract(n, ROOT / "prior")
    run("nested_prior", *PY, "-c", "import sys,unittest; sys.path[:0]=['tests']; unittest.main(module=None)",
        "-v", *sorted(original), cwd=ROOT / "prior", status=1)
    repeat = failed("nested_prior")
    save("nested_control", {"candidate": original, "baseline": repeat, "same": original == repeat})
    assert original == repeat


def compatibility():
    for name, args in [("regression", []), ("regression_wheel", ["--tree", TREE])]:
        r = json.loads(run(name, *ISO, K / "tools/regression.py", "--repo", SRC, "--expect", "2.7.2", *args))
        assert r["F1_F2_F3"] and r["snapshots"] == 160 and r["old_calls"] == 1280 and not r["differences"]
    run("review", sys.executable, "-I", "-B", "-X", "utf8", K / "review271/reviews/270/verify.py",
        "--stage", "after", "--repo", SRC)


def scale():
    for package, version in ((OLD, "2.7.1"), (WHEEL, "2.7.2")):
        run("scale_" + version, *ISO, Q / "scale.py", package, K, version)


def summary():
    checks = {}
    for label in ("all", "isolated", "focus"):
        stderr = (LOG / (label + ".stderr")).read_text(encoding="utf-8")
        status = json.loads((LOG / (label + ".json")).read_bytes())
        total = re.search(r"^Ran (\d+) tests in", stderr, re.M)
        assert total
        failures = re.findall(r"^(?:FAIL|ERROR): (.+)$", stderr, re.M)
        skipped = re.findall(r"^test_.+ \.\.\. skipped .+$", stderr, re.M)
        tests = int(total[1])
        checks[label] = {"exit": status["exit"], "tests": tests, "passed": tests - len(failures) - len(skipped),
                         "failures": failures, "skipped": skipped, "sec": status["sec"]}
        if label == "all":
            assert status["exit"] == 1 and failures
        else:
            assert status["exit"] == 0 and not failures
    assert checks["all"]["tests"] == checks["isolated"]["tests"]
    before = json.loads((LOG / "before.stdout").read_bytes())["cases"]
    after = json.loads((LOG / "tree.stdout").read_bytes())["cases"]
    assert before == json.loads((LOG / "restored.stdout").read_bytes())["cases"]
    assert after == json.loads((LOG / "source.stdout").read_bytes())["cases"]
    changes = [name for name in before if before[name]["actual"] != after[name]["actual"]]
    assert len(changes) == 7
    profiles = json.loads((LOG / "profiles.json").read_bytes())
    pages = [p for trial in profiles.values() for g in trial.get("goals", {}).values() for p in g["pages"]]
    assert all(p["api_equals_mcp_equals_cli"] and p["bytes"] <= 24576 for p in pages)
    with ZipFile(D / "MODIFIED_FILE.zip") as archive:
        assert all(sha(archive.read(k)) == digest(SRC / k) for k in archive.namelist() if not k.endswith("/"))
    assert digest(ROOT / "build/dist" / WHEEL.name) == digest(WHEEL) == EXPECTED
    pairwise = json.loads((LOG / "reference.stdout").read_bytes())
    pairwise.pop("package")
    assert pairwise["differences"] == 0
    assert json.loads((LOG / "nested_control.json").read_bytes())["same"]
    for row in profiles.values():
        row.pop("import", None)
        row.pop("server", None)
    save("summary", {"wheel": EXPECTED, "tests": checks, "changed": changes, "pages": len(pages),
                     "transaction": json.loads((LOG / "transaction.json").read_bytes()),
                     "rebuild": json.loads((LOG / "package.json").read_bytes()),
                     "paired": pairwise, "profiles": profiles,
                     "scale": [json.loads(p.read_bytes()) for p in sorted(LOG.glob("scale_*.stdout"))],
                     "without_meter": json.loads((LOG / "without_meter.stdout").read_bytes()),
                     "max_size": max(p["bytes"] for p in pages), "edges": json.loads((LOG / "edges.stdout").read_bytes())["count"],
                     "review": (LOG / "review.stdout").read_text(encoding="utf-8"),
                     "scripts": {p.name: digest(p) for p in sorted(Q.glob("*.py"))},
                     "files": {p.name: digest(p) for p in LOG.iterdir() if p.is_file() and p.name != "summary.json"}})


def install():
    venv = ROOT / "venv"
    assert not venv.exists()
    run("newvenv", *PY, "-m", "venv", venv)
    python = venv / "Scripts/python.exe"
    pip = [python, "-I", "-B", "-X", "utf8", "-m", "pip"]
    run("deps", *pip, "install", "mcp==2.3.0")
    run("packages", *pip, "list")
    run("initial", *pip, "check")


def outside_checkout():
    # Вторая установка без extras: и рабочий каталог, и импорт физически вне Git.
    with tempfile.TemporaryDirectory(prefix="qa272-wheel-") as outside:
        work = Path(outside).resolve()
        assert not work.is_relative_to(W.parents[1])
        assert not any((p / ".git").exists() for p in (work, *work.parents))
        run("bare_venv", *PY, "-m", "venv", work / "v", cwd=work)
        bin_dir = work / "v/Scripts"
        shell = bin_dir / "continuum-next.exe"
        python = [bin_dir / "python.exe", "-I", "-B", "-X", "utf8"]
        run("bare_install", *python, "-m", "pip", "install", "--no-index", WHEEL, cwd=work)
        run("bare_check", *python, "-m", "pip", "check", cwd=work)
        run("bare_import", *python, "-c",
            "from pathlib import Path; import continuum_next as c; from importlib.util import find_spec; "
            "assert c.__version__ == '2.7.2' and Path(c.__file__).resolve().is_relative_to(Path.cwd()); "
            "assert not find_spec('mcp') and not find_spec('experiments'); print(c.__version__, c.__file__)", cwd=work)
        assert run("bare_version", shell, "--version", cwd=work).decode().strip() == "continuum-next 2.7.2"
        profiles = ROOT / "profiles"
        policy = json.loads((profiles / "policy.json").read_bytes())
        shutil.copyfile(profiles / "original.db", work / "copy.db")
        shutil.copyfile(profiles / "policy.json", work / "policy.json")
        body = run("bare_read", shell, "--db", work / "copy.db", "--strict", "--actor", "reviewer", "--json",
                   "recommend", policy["task_id"], "--objective", "note_rank", "--policy", "policy.json",
                   "--version", "v2", "--conditions", "bench", "--compare-history", cwd=work)
        assert body.decode() == json.loads((LOG / "upgrade.stdout").read_bytes())["goals"]["note_rank"]["pages"][0]["cli"]["stdout"]


def profile():
    python = ROOT / "venv/Scripts/python.exe"
    cli = ROOT / "venv/Scripts/continuum-next.exe"
    cmd = [python, "-I", "-B", "-X", "utf8"]
    pip = [*cmd, "-m", "pip"]
    profile_dir = ROOT / "profiles"
    profile_dir.mkdir()
    results = {}
    for tag, package, stages in [
        ("clean272", WHEEL, ["clean"]),
        ("base271", OLD, ["original"]),
        ("upgrade272", WHEEL, ["upgrade"]),
        ("rollback271", OLD, ["backup", "after_write"]),
    ]:
        version = "2.7.1" if package == OLD else "2.7.2"
        assert digest(package) == (PREVIOUS if package == OLD else EXPECTED)
        run(tag + "_pip", *pip, "install", "--no-index", "--no-deps", "--force-reinstall", package)
        run(tag + "_deps", *pip, "check")
        assert run(tag + "_cli", cli, "--version", cwd=profile_dir).decode().strip() == f"continuum-next {version}"
        for stage in stages:
            result = json.loads(run(stage, *cmd, Q / "profile_qa.py", stage, version, K, cwd=profile_dir))
            result.pop("metadata")
            for goal in result.get("goals", {}).values():
                for page in goal["pages"]:
                    page.pop("cli")
                goal["first"].pop("observations")
            results[stage] = result
            if stage == "original":
                for dst in ("backup.db", "upgrade.db"):
                    shutil.copyfile(profile_dir / "original.db", profile_dir / dst)
            if stage == "upgrade":
                shutil.copyfile(profile_dir / "upgrade.db", profile_dir / "after_write.db")
    base = results["original"]["before"]
    assert base == results["original"]["after"] == results["backup"]["before"] == results["backup"]["after"]
    assert base == results["upgrade"]["before"] != results["upgrade"]["after"]
    assert results["upgrade"]["after"] == results["after_write"]["before"] == results["after_write"]["after"]
    save("profiles", results)


if __name__ == "__main__":
    assert __debug__ and digest(WHEEL) == EXPECTED
    {"patch": patch, "wheel": wheel, "tests": tests, "compatibility": compatibility,
     "install": install, "profile": profile, "focus": focus, "isolated": independent_temp, "binding": binding,
     "scale": scale, "outside": outside_checkout, "reference": reference, "summary": summary,
     "control": nested_controls, "verify_edges": verify_edges, "no_meter": no_meter,
     "edges": lambda: run("edges", *ISO, Q / "edges.py", TREE, K, SRC)}[MODE]()
