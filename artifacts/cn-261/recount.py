"""Автономная сверка приёмки. Не импортирует продукт и не запускает клиенты."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import zipfile


def read(path):
    return json.loads(path.read_bytes())


def unit(log):
    text = log.read_text(encoding="utf-8")
    n = int(re.search(r"Ran (\d+) tests?", text)[1])
    ids = re.findall(r"^test_\S+ \((test_\S+?)\) \.\.\.", text, re.M)
    assert len(set(ids)) == n, (log, n, len(set(ids)))
    return set(ids)


def panel(probe):
    total = hit = blocked = wrong = missed = 0
    assert len(probe["cases"]) == 14
    for case in probe["cases"].values():
        expected, actual = set(case["expected_blocked"]), set(case["blocked"])
        total += 10
        hit += 10 - len(expected ^ actual)
        blocked += len(actual)
        wrong += len(actual - expected)
        missed += len(expected - actual)
    assert len(probe["mismatches"]) == wrong + missed
    return hit, total, total - blocked, blocked, wrong, missed


def verify(folder):
    wheel = read(folder / "wheel.json")
    assert sha256((folder / wheel["name"]).read_bytes()).hexdigest() == wheel["sha256"]
    index = read(folder / "VERIFICATION.txt")
    for name, expected in index["inputs"].items():
        assert sha256((folder / name).read_bytes()).hexdigest() == expected, name
    checks = {r["role"]: r for r in index["checks"] if "role" in r}
    for left, right in (("BASELINE", "ROLLBACK"), ("MODIFIED", "REAPPLIED")):
        assert all(checks[left][k] == checks[right][k] for k in ("code", "stdout", "stderr", "sha256"))
    assert checks["MODIFIED"]["stdout"] != checks["BASELINE"]["stdout"]
    tag = index["after"]
    hashes = read(folder / (tag + ".snapshot.json"))["files"]
    with zipfile.ZipFile(folder / wheel["name"]) as archive:
        for name, expected in hashes.items():
            if name.startswith("continuum_next/") and name.endswith(".py"):
                assert sha256(archive.read(name)).hexdigest() == expected, name
    print(tag, "wheel, patch, rollback OK")
    prev = Path(__file__).parent / "checks" / ("base260" if tag == "fix261" else "fix261")
    for platform in ("windows", "ubuntu"):
        root = folder / "checks" / tag / platform
        snapshots = [root / (tag + ".json")]
        if platform == "windows":
            snapshots.append(root / "installed.json")
        for path in snapshots:
            review = read(path)
            assert review["differences"] == review["skipped"] == []
            result = review["probes"]["panel"]
            assert panel(result["openapi"]) == (140, 140, 110, 30, 0, 0)
            assert panel(result["whole_file_control"]) == (40, 140, 10, 130, 100, 0)
        api = read(root / "cn_openapi.stdout")
        assert api["intervals"]["observations"] == 2352 and not api["intervals"]["mismatches"]
        rows = api["coverage"]["rows"]
        positive = [r for r in rows if r["proof_expected"]]
        false = sum(r["state"] == "measured" for r in rows if not r["proof_expected"])
        refusals = sum(r["state"] != "measured" for r in positive)
        assert not false and len(positive) == 25 and len(rows) == 28
        assert [(r["action"], r["finish"], r["recorded"]) for r in read(root / "cn_panel.stdout")] == [
            ("use", "accepted", True), ("recheck", "blocked_basis", False), ("recheck", "blocked_basis", False)]
        delivery = read(root / "cn_delivery.stdout")
        assert delivery["rejected_old"] and delivery["completion"] == "verified" and delivery["audit"]["events"] == 7
        old_ids = unit(prev / platform / "tests.stderr")
        new_ids = unit(root / "tests.stderr")
        assert old_ids <= new_ids, sorted(old_ids - new_ids)
        print(platform, len(new_ids), "tests; added", len(new_ids - old_ids), "removed 0;",
              "panel 140/140; byte control 40/140; hard:", refusals, "/25 extra, 0/3 false")
    client = folder / "checks" / tag / "windows"
    assert read(client / "profile-test.stdout")["checks"] == read(client / "profile-rollback.stdout")["checks"]
    print("Six recommendations agree with the restored client.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent)
