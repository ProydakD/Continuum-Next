"""Проверка 2.7.2 вне рабочего профиля. Нужны Python 3.11+, Git, sh, но не API и не Transfer5."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent
RC = ROOT / "accepted"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_files():
    names = set()
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        path = ROOT / name
        check(name not in names and path.is_file() and not path.is_symlink()
              and ROOT in path.resolve().parents and digest(path) == expected, name)
        names.add(name)
    return len(names)


def scenario(label, code, version, error_count):
    base = ROOT / "logs/rc4" / label
    header = read(base.with_suffix(".json"))
    check(header["exit"] == code == header["expected"], label)
    for stream in ("out", "err"):
        data = base.with_suffix("." + stream).read_bytes()
        check(sha256(data).hexdigest() == header["streams"][stream]["original_sha256"], label)
        check(data in (RC / "VERIFICATION.txt").read_bytes(), "ledger " + label)
    result = read(base.with_suffix(".out"))
    check(len(result["cases"]) == 14 and len(result["errors"]) == error_count
          and result["version"] == version, label)
    sample = result["cases"]["other_env"]["actual"]
    check(sample["recommended"] == ("scan.b" if not code else None), label)
    if not code:
        check(sample["estimates"] == {"scan.b": "2/3", "scan.a": "1/2"}, "hit")
        check(result["cases"]["target_miss"]["actual"]["estimates"]["scan.b"] == "1/3", "miss")
        check(all(t["ok"] for t in result["cases"].values()), "veto")
    return header["cmd"], digest(base.with_suffix(".out"))


def compare(tree, pack):
    actual = {p.relative_to(tree).as_posix(): digest(p) for p in tree.rglob("*") if p.is_file()}
    with zipfile.ZipFile(pack) as archive:
        check(not archive.testzip(), pack.name)
        expected = {p: sha256(archive.read(p)).hexdigest() for p in archive.namelist()}
    check(actual == expected, pack.name)


def apply_and_restore():
    files = read(RC / "files.json")
    before, after = RC / "BASELINE.zip", RC / "MODIFIED_FILE.zip"
    patch = RC / "DIFF_FILE.patch"
    for file, field in ((before, "base_zip"), (after, "modified_zip"), (patch, "patch")):
        check(digest(file) == files[field], str(file))
    shell = shutil.which("sh")
    if os.name == "nt" and Path("C:/Program Files/Git/bin/sh.exe").is_file():
        shell = "C:/Program Files/Git/bin/sh.exe"
    check(shell, "sh required")
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        tree = temp / "copy"
        with zipfile.ZipFile(before) as archive:
            archive.extractall(tree)
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(temp), PYTHONDONTWRITEBYTECODE="1")
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "PYTHONPATH"):
            env.pop(key, None)
        def run(*cmd):
            subprocess.run(cmd, cwd=tree, check=True, env=env)

        compare(tree, before)
        for i in (0, 1):
            command = ["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error"]
            run(*command, "--check", str(patch))
            run(*command, str(patch))
            compare(tree, after)
            if not i:
                run(shell, (RC / "ROLLBACK.sh").as_posix(), tree.as_posix())
                compare(tree, before)
        backup = temp / "rollback.zip"
        shutil.copyfile(after, backup)
        run(shell, (RC / "ROLLBACK.sh").as_posix(), backup.as_posix())
        check(digest(backup) == digest(before), "archive restored")
        package = RC / "wheel/continuum_next-2.7.2-py3-none-any.whl"
        spec = read(RC / "wheel.json")
        check(digest(package) == spec["sha256"], "wheel")
        with zipfile.ZipFile(package) as wheel:
            check(spec["files"] == {p: sha256(wheel.read(p)).hexdigest() for p in wheel.namelist()},
                  "wheel manifest")
            mods = [p for p in wheel.namelist() if p.endswith(".py")]
            check(len(mods) == spec["modules"] == 50 and
                  all(wheel.read(p) == (tree / p).read_bytes() for p in mods), "package contents")
            check(b"Version: 2.7.2" in wheel.read("continuum_next-2.7.2.dist-info/METADATA").splitlines(),
                  "package version")
        run(sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c",
            "import sys; sys.path.insert(0,sys.argv[1]); import continuum_next as cn;"
            "assert cn.__version__ == '2.7.2' and cn.__file__.startswith(sys.argv[1])", str(package))


def main():
    count = verify_files()
    stages = [scenario(*args) for args in (
        ("BASELINE", 1, "2.7.1", 8), ("MODIFIED", 0, "2.7.2", 0),
        ("ROLLBACK", 1, "2.7.1", 8), ("REAPPLIED", 0, "2.7.2", 0))]
    check(all(c == stages[0][0] for c, _ in stages) and stages[:2] == stages[2:], "roundtrip")
    for v in ("2.7.1", "2.7.2"):
        panel = read(ROOT / "p3" / v / "comparison.json")
        check(panel["assigned"] == 72000 and not any(panel["changed"].values())
              and panel["equal_groups"] == 90, "P3 " + v)
    for name in ("src-1280", "wheel-1280"):
        data = read(ROOT / "logs/rc4" / (name + ".out"))
        check(data["old_calls"] == 1280 and not data["differences"] and data["F1_F2_F3"], name)
    check(read(ROOT / "roles/release_qa/logs/reference.stdout")["differences"] == 0, "pairwise")
    apply_and_restore()
    print(f"OK: {count} hashes, recorded 14 cases x4, 1280 x2 and P3. Re-applied patch, rollback and import.")


if __name__ == "__main__":
    main()
