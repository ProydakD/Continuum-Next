"""Автономная сверка поставки 2.7.3; сеть, установка и сборка не нужны."""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, UTC
from zipfile import ZipFile


EXPECTED = "0235a0ede02cb7d10d368a93045752ff13939284d08f504a3c780f0e4415d315"
PYTHON = ["python", "-I", "-S", "-B", "-X", "utf8"]
PRODUCT = "delivery/artifacts/cn-273"
KIT = "delivery/.work/CN273-T6"
SELECTED = "continuum_next/planning_history.py"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def digests(tree):
    return {f.relative_to(tree).as_posix(): sha(f.read_bytes()) for f in tree.rglob("*") if f.is_file()}


def utc():
    return datetime.now(UTC).isoformat()


def verify_wheel(wheel, source):
    info = "continuum_next-2.7.3.dist-info/"
    modules = {n for n in source if n.startswith("continuum_next/") and n.endswith(".py")}
    metadata = {info + n for n in ("WHEEL", "METADATA", "RECORD", "entry_points.txt",
                                   "top_level.txt", "licenses/LICENSE")}
    with ZipFile(wheel) as z:
        check(len(z.namelist()) == len(set(z.namelist())), "duplicate wheel members")
        check(set(z.namelist()) == modules | metadata, "unexpected packaged files")
        rows = list(csv.reader(io.StringIO(z.read(info + "RECORD").decode())))
        check(len(rows) == len(z.namelist()) and {r[0] for r in rows} == set(z.namelist()), "RECORD")
        for name, digest, size in rows:
            content = z.read(name)
            if name in modules:
                check(sha(content) == source[name], name)
            if name == info + "RECORD":
                check((digest, size) == ("", ""), name)
            else:
                b64 = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
                check((digest, size) == ("sha256=" + b64, str(len(content))), name)
        check(b"Version: 2.7.3" in z.read(info + "METADATA").splitlines(), "version")
        check(z.read(info + "top_level.txt").strip() == b"continuum_next", "wheel root")
    return dict(records=len(rows), modules=len(modules), module_sha256_equal=True)


def examine(archive, out, bash, tmp):
    logs = []
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "PROGRAMFILES", "LANG"}}
    home = str(tmp / "private")
    Path(home).mkdir()
    env.update(HOME=home, USERPROFILE=home, TMP=home, TEMP=home, TMPDIR=home,
               APPDATA=home, LOCALAPPDATA=home, GIT_CONFIG_NOSYSTEM="1", PIP_NO_INDEX="1")

    def run(label, argv, expected=0, cwd="."):
        start = utc()
        cmd = [sys.executable if argv[0] == "python" else argv[0], *argv[1:]]
        result = subprocess.run(cmd, cwd=tmp / cwd, env=env, capture_output=True)
        logs.append(dict(label=label, start=start, end=utc(), argv=argv, cwd=cwd,
                         exit=result.returncode, expected=expected,
                         stdout=sha(result.stdout), stderr=sha(result.stderr)))
        for stream in ("stdout", "stderr"):
            (out / f"{label}.{stream}").write_bytes(getattr(result, stream))
        (out / "commands.json").write_bytes(json.dumps(logs, indent=2, ensure_ascii=False).encode())
        print(label, result.returncode, flush=True)
        check(result.returncode == expected, label)
        return result.stdout

    check(sha(archive.read_bytes()) == EXPECTED, "archive")
    delivery = tmp / "delivery"
    with ZipFile(archive) as package:
        check(len({n.casefold() for n in package.namelist()}) == len(package.namelist()), "duplicates")
        package.extractall(delivery)
    before = digests(delivery)
    product = tmp / PRODUCT
    verify = json.loads(run("verify", [*PYTHON, PRODUCT + "/verify.py"]))
    manifest = json.loads((product / "BASE.json").read_bytes())
    patch = product / "source.patch"
    check(sha(patch.read_bytes()) == manifest["candidate_patch"], "patch")
    tree = tmp / "src"
    baseline = delivery / "baseline-2.7.2.zip"
    check(sha(baseline.read_bytes()) == "b5c4397657d49b659245dc5e11aca45fc8d10b9fac46f82410279aaad3431504",
          "base archive")
    with ZipFile(baseline) as z:
        check(z.comment.decode() == manifest["base"], "base reference")
        # Выбираем только продукт и пути патча, без истории и прошлых очередей.
        original = {}
        for name in z.namelist():
            if name in manifest["files"] or name.startswith("continuum_next/") and name.endswith(".py"):
                original[name] = sha(z.read(name))
                z.extract(name, tree)
    check(all(original.get(n) == pair["base"] for n, pair in manifest["files"].items()), "original")
    modified = original | {n: pair["new"] for n, pair in manifest["files"].items()}
    wheel, = (product / "accepted/wheel").glob("*.whl")
    check(verify["wheel"] == sha(wheel.read_bytes()), "wheel hash")
    wheel_info = verify_wheel(wheel, modified)
    with ZipFile(wheel) as bundle:
        bundle.extractall(tmp / "wheel")

    outcomes = []
    for label, expected, rc in (("BASELINE", original, 1), ("MODIFIED", modified, 0),
                                ("ROLLBACK", original, 1), ("REAPPLIED", modified, 0),
                                ("WHEEL", None, 0)):
        if label in ("MODIFIED", "REAPPLIED"):
            apply = ["git", "-c", "core.autocrlf=false", "apply"]
            run(label + "-check", [*apply, "--check", "../" + PRODUCT + "/source.patch"], cwd="src")
            run(label + "-apply", [*apply, "../" + PRODUCT + "/source.patch"], cwd="src")
        if label == "ROLLBACK":
            single = tmp / "isolated.py"
            single.write_bytes((tree / SELECTED).read_bytes())
            run("rollback-file", [bash, PRODUCT + "/ROLLBACK.sh", "isolated.py"])
            check(sha(single.read_bytes()) == original[SELECTED], "individual rollback")
            run("rollback-tree", [bash, PRODUCT + "/ROLLBACK.sh", "src"])
        target = "wheel" if expected is None else "src"
        if expected is not None:
            check(digests(tree) == expected, "source " + label)
        stdout = run(label, [*PYTHON, KIT + "/tools/check_273.py", "--repo", target,
                             "--stage", "after"], rc)
        result = json.loads(stdout)
        counts = [result["checks"], result["failures"], result["choice_changes"],
                  result["legacy_272"]["passed"]]
        check(counts == [216, 24 * rc, 8 * rc, 14], label)
        outcomes.append(dict(label=label, checks=counts[0], failures=counts[1], choice_changes=counts[2],
                             legacy_passed=counts[3], exit=rc, sha256=sha(stdout),
                             files=len(expected) if expected is not None else wheel_info["records"],
                             module=sha((tmp / target / SELECTED).read_bytes())))
    check(outcomes[0]["sha256"] == outcomes[2]["sha256"], "baseline != rollback")
    check(len({outcomes[i]["sha256"] for i in [1, 3, 4]}) == 1, "modified != reapplied or wheel")
    check(before == digests(delivery) and sha(archive.read_bytes()) == EXPECTED, "delivery changed")
    inputs = {n: h for n, h in before.items() if n.endswith((
        "baseline-2.7.2.zip", "tools/check_273.py", "cn-273/verify.py", "cn-273/BASE.json",
        "cn-273/source.patch", "cn-273/ROLLBACK.sh", "cn-273/SHA256SUMS", ".whl"))}
    return dict(archive=EXPECTED, inputs=inputs, verify=verify, wheel=wheel_info, commands=len(logs),
                outcomes=outcomes, delivery_files=len(before), patch_entries=len(manifest["files"]),
                delivery_unchanged=True, python=sys.version, start=logs[0]["start"], end=utc())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bash", default="bash")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="q3-") as work:
        summary = examine(args.archive, args.out, args.bash, Path(work))
    (args.out / "summary.json").write_bytes(json.dumps(summary, indent=2, ensure_ascii=False).encode())
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
