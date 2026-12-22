"""Полный перебор флагов трёх узлов на двух установленных клиентах. Только временные БД."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def fixture(db, default, flags):
    task = db.create_task("Signal", "Replay", "Verify", version="v1", complete_basis=default)["id"]
    db.claim_task(task, expected_revision=1)
    entries = []
    for key, parent, flag in zip("abc", ([], ["A"], ["B"]), flags, strict=True):
        claim = dict(kind="claim", id=key.upper(), requires=parent, text="measured " + key)
        if flag is not None:
            claim["complete_basis"] = flag
        entries.append(claim)
        entries.append(dict(kind="evidence", id=key, source=key, claim=key.upper(), stance="supports",
                            conditions="prod", text="observed", sha256=sha256(key.encode()).hexdigest()))
    db.finish_task(task, "verified", entries=entries, conclusions=["C"], expected_revision=2, version="v1")
    previous, ref = task, "c"
    for label in ("signal", "second"):
        published = db.publish_rule(label, "signal", kind="business", scope="client", reason="measurement",
                                    conditions="prod", source="c", sha256=sha256(b"c").hexdigest(),
                                    origin_task=previous, origin_evidence=ref, expected_revision=0)
        previous, ref = published["id"], "primary"
    db.rebuild_index()


def inspect(path, expected_version, create):
    import continuum_next as cn

    assert sys.flags.isolated and Path(cn.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert cn.__version__ == expected_version
    result = Counter(incorrect_use=0, wrong_nodes=0)
    for i, (default, *flags) in enumerate(product((False, True), *((None, False, True),) * 3)):
        effective = [default if flag is None else flag for flag in flags]
        complete = all(effective)
        db = cn.Store(path / f"{i}.db", actor="check", strict=True, watch=path / "watch.json", create=create)
        if create:
            fixture(db, default, flags)
        before = db.audit(diagnostics=True)
        assert before["index_ready"] == create
        for stage in range(1 if create else 2):
            if stage:
                db.rebuild_index()
                assert db.audit(diagnostics=True)["index_ready"]
            for version in ("v1", "v2", "v3"):
                expected = version == "v1" or complete
                rules = db.project_rules(version=version, conditions="prod")["rules"]
                assert len(rules) == 2
                for rule in rules:
                    query = dict(task_id=rule["id"], version=version, conditions="prod", for_use=True)
                    focused = db.context(**query)
                    assert focused == db.context(**query, full_scan=True)
                    claims = {c["id"]: c for c in focused["matches"][0]["claims"]}
                    assert set(claims) == {"dep.1", "dep.2", "rule"}
                    for n, key in enumerate(("dep.1", "dep.2", "rule"), 1):
                        permitted = version == "v1" or all(effective[:n])
                        if (claims[key]["action"] == "use") != permitted:
                            assert expected_version == "2.3.0" and not permitted, (i, default, flags, key, version)
                            result["wrong_nodes"] += 1
                        result["nodes"] += 1
                    claim = claims["rule"]
                    assert rule["current"] and (claim["action"] == "use") == rule["usable"]
                    if rule["usable"] != expected:
                        assert expected_version == "2.3.0" and not expected, (i, default, flags, rule["key"], version)
                        result["incorrect_use"] += 1
                    result["checked"] += 1
        assert db.audit()["anchor"] == before["anchor"]
        result["complete" if complete else "partial"] += 1
    return dict(client=expected_version, **result)


def matrix(old, new):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        sources = []
        for label in "abc":
            (root / label).write_bytes(label.encode())
            sources.append(dict(kind="file", source=label, path=label, conditions="prod"))
        (root / "watch.json").write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")

        def client(py, directory, version, originals=None):
            directory.mkdir()
            code = ("import runpy,sys,json,pathlib; module=runpy.run_path(sys.argv[1]);"
                    "print(json.dumps(module['inspect'](pathlib.Path.cwd(),sys.argv[2],sys.argv[3]=='create')))")
            # Открываем только копии закрытых тестовых файлов при том же watch.
            if originals:
                for file in originals.glob("*.db"):
                    (directory / file.name).write_bytes(file.read_bytes())
            for name in ("watch.json", "a", "b", "c"):
                (directory / name).write_bytes((root / name).read_bytes())
            return json.loads(subprocess.check_output([py, "-I", "-B", "-c", code, str(Path(__file__).resolve()),
                                                       version, "copy" if originals else "create"], cwd=directory))

        previous = root / "legacy"
        legacy = client(old, previous, "2.3.0")
        saved = {p.name: sha256(p.read_bytes()).digest() for p in previous.glob("*.db")}
        new_cases = client(new, root / "current", "2.3.1")
        copied = client(new, root / "copies", "2.3.1", previous)
        assert len(saved) == 54 and saved == {p.name: sha256(p.read_bytes()).digest() for p in previous.glob("*.db")}
        return dict(legacy=legacy, copied_before_after_reindex=copied, new=new_cases)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("usage: basis_matrix.py OLD_PYTHON NEW_PYTHON")
    print(json.dumps(matrix(*(Path(p).absolute() for p in sys.argv[1:])), indent=2))
