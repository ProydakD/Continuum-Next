"""Проверка поставки без установки, запуска модели или чтения пользовательского профиля."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
RC = ROOT / "accepted"
PIN = "b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136"


def read(path):
    return json.loads(path.read_bytes())


def hash_file(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(value, reason):
    if not value:
        raise ValueError(reason)


def verify():
    hashes = (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    seen = set()
    for line in hashes:
        expected, name = line.split(None, 1)
        file = (ROOT / name).resolve()
        require(file.is_relative_to(ROOT) and name not in seen and hash_file(file) == expected, name)
        seen.add(name)
    state, core = read(RC/"files.json"), read(RC/"core.json")
    require(state["base"] == core["base"] == "7940fff141ddd054cd996d32508b098edc7d7456", "wrong base")
    require(hash_file(RC/"DIFF_FILE.patch") == core["patch"], "patch")
    for side, field, archive in (("old", "base_zip", "BASELINE.zip"), ("new", "modified_zip", "MODIFIED_FILE.zip")):
        require(hash_file(RC/archive) == state[field], archive)
        with ZipFile(RC/archive) as z:
            expected = {k: v[side] for k, v in state["files"].items() if v[side] is not None}
            require(sorted(z.namelist()) == sorted(expected), "duplicate or missing patch member")
            for name, value in expected.items():
                require(sha256(z.read(name)).hexdigest() == value, name)
    wheel = RC / "wheel/continuum_next-2.7.1-py3-none-any.whl"
    require(hash_file(wheel) == core["wheel"] == PIN == read(RC/"repeated-wheel.json")["independent"], "wheel")
    with ZipFile(wheel) as z:
        modules = {name: sha256(z.read(name)).hexdigest() for name in z.namelist() if name.endswith(".py")}
        require(modules == core["modules"], "installed code")
        for name, values in state["files"].items():
            if name.startswith("continuum_next/"):
                require(values["new"] == modules[name], name)
    logs = RC/"logs"
    for label, code in (("BASELINE", 2), ("MODIFIED", 0), ("ROLLBACK", 2)):
        record = read(logs/(label+".json"))
        require(record["code"] == code == int((logs/(label+".exit")).read_bytes()), label)
        require(record["args"] == read(logs/"BASELINE.json")["args"], "different test input")
        for suffix in (".stdout", ".stderr"):
            require(hash_file(logs/(label+suffix)).encode() in (RC/"VERIFICATION.txt").read_bytes(),
                    "capture not tied to transaction")
            if label == "ROLLBACK":
                require(hash_file(logs/("BASELINE"+suffix)) == hash_file(logs/("ROLLBACK"+suffix)), "rollback")
    require(read(logs/"BASELINE.stdout")["differences"] ==
            ["history_conflict", "direct_hypotheses", "method_identity"], "baseline")
    require(read(logs/"MODIFIED.stdout")["differences"] == [], "candidate differences")
    for check in ("compat-after", "wheel-compat"):
        result = read(logs/(check+".stdout"))
        require(result["comparisons"] == 1280 and not result["differences"], check)
    comparison = read(RC/"p3/comparison.json")
    require(comparison["changed_probe"] == comparison["changed_decision"] == 0
            and comparison["equal_groups"] == 90 and comparison["same_assignments_except_snapshot"] == 72000, "P3")
    require(PIN in (ROOT/"qa/README.ru.md").read_text("utf-8"), "QA candidate")
    print(json.dumps(dict(files=len(seen), version=core["version"], modules=len(modules), wheel=PIN,
                          patch=core["patch"], transaction=[2, 0, 2], P3=72000)))


if __name__ == "__main__":
    verify()
