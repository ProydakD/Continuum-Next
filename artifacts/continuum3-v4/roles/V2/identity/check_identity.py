"""Независимая открытая диагностика IV; исполняется только на отдельной копии."""
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import sys

ROOT = Path(sys.argv[1]).resolve()
assert ROOT.name == "review-v2-identity" and __debug__
SRC = ROOT / "seal1"
V2 = Path(__file__).resolve().parents[1]
T = V2.parents[1]
PATCH = "86771a65d4ba1a92a6ebfc635c71fdf53b0263365903124c1e21cf41ba3e3324"
ORIGINAL = "60d74cdea1bae05a3edbd11e96a49af81eee26eb0f90a1102a19d50cdb019727"
PRIOR = "0c2ca5742b034cfb8826fe3803553f6e416ec9f09cb1d327e090fbc4237a0f24"
FILE = Path("experiments/continuum3_v4/adaptation_controls.py")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, sort_keys=True, ensure_ascii=False, indent=2)
        out.write("\n")


def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("offline only")


sys.addaudithook(guard)
assert digest(V2 / "README.md") == "7ab392c5c849c44c2a3da73c550b72046ff559349cbc1a1233cf295981996351"
assert digest(V2 / "post/check_post.py") == "2ce591e4355404a94cc2135cdb22fe48c1f285fe8d7132693d0fec142c97d0f8"
assert digest(V2 / "post/README.md") == "a3b6d05d07e0f950c797823e819043e4ab783b5b05c58436ef4fa87ab6789dba"
assert digest(V2 / "reissue.py") == PRIOR
assert digest(V2 / "results.json") == "391c7bc98e43e4996f909e4dfca69db7640e95b5649a1d569634823d69c575e6"
assert digest(ROOT.parent / "seal1" / FILE) == ORIGINAL
assert digest(SRC / FILE) == digest(T / "supplements/iv-identity/MODIFIED_FILE.py") == PATCH
assert digest(T / "prereg.json") == "85be34cb1f95a9fdb3f3439b6532a92139cb2c5e5949c3487062bc62f7f444c6"
assert digest(T / "core.json") == "2faa27ab8ac085021c7fffbe9ba5d6967bea0b1ad7d2aa64f9d2c0ea8a840811"
for k, v in read(T / "core.json")["modules"].items():
    assert digest(SRC / k) == v
for k, v in read(T / "prereg.json")["code"].items():
    assert digest(SRC / FILE.parent / k) == (PATCH if k == FILE.name else v)
os.chdir(SRC)
sys.path.insert(0, str(SRC))

import continuum_next
from experiments.continuum3_v4 import adaptation_controls as controls
from experiments.continuum3_v4.adaptation_controls import _task, _pay, _release, _block
from experiments.continuum3_v4.memory import Memory

assert continuum_next.__version__ == "2.7.1"
assert Path(controls.__file__).resolve() == SRC / FILE
assert Path(continuum_next.__file__).resolve().is_relative_to(SRC)

# Из оригинального reissue.py берём неизменённую функцию attempt, не старый
# загрузчик run.py: он намеренно принимает только прежний замороженный код.
nodes = ast.parse((V2 / "reissue.py").read_text(encoding="utf-8")).body
[attempt_node] = [n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == "attempt"]
exec(compile(ast.Module(body=[attempt_node], type_ignores=[]), "reissue.py", "exec"))


def revoke_first_audit(m):
    for key in ("audit.0.4", "probe.0.4.0", "task.0.4"):
        assert key in m.revoke(key, "retired measurement")


def edge(mode, case):
    path = ROOT / "edge" / mode / case
    log = []
    with Memory(path, mode, page_size=3, batch_size=8) as m:
        for i, (cause, probes) in enumerate([(0, [0]), (1, [0, 1]), (2, [2]), (0, [0])], 1):
            _pay(m, log, _task(0, i), cause, cause, probes)
        initial = m.record("audit.0.4")
        if case == "retired-before-ban":
            revoke_first_audit(m)
        _block(m, log, "conflict")
        if case == "retired-after-ban":
            revoke_first_audit(m)
        ban = m.record("ban.0.0")
        m.restart()
        reused = case.startswith("retired-")
        n = 4 if reused else 8
        audit = f"audit.0.{n}"
        if case == "replay-entire-pair":
            m.put("task.0.4", _task(0, 4))
            m.put("audit.0.4", initial["value"], metadata=initial["metadata"])
            audit = "audit.0.4"
        else:
            _pay(m, log, _task(0, n), 0, 0, [])
            assert log[-1]["judge"]["audit_cost"] == 1
        m.restart()
        payment_before = m.record("spent." + audit)
        if case in ("replace-task", "replace-audit"):
            key = "task.0.8" if case == "replace-task" else audit
            prior = m.record(key)
            m.put(key, prior["value"], metadata=prior["metadata"])
            assert payment_before and m.record("spent." + audit) == payment_before
            field = "task" if case == "replace-task" else "audit"
            assert payment_before["value"][field] != m.record(key)["revision"]
        m.restart()
        payment_after = m.record("spent." + audit)
        released = _release(m, audit)
    with Memory(path, mode, page_size=3) as m:
        assert released == (m.record("ban.0.0") is None)
        assert bool(m.record("link")) == released and m.record("ban.0.2")
        assert m.get("independent") == 1 and m.get("derived") is None
        evidence = m.record(audit)
        expected = case == "new-audit"
        assert released == expected
        assert m.record("spent." + audit) == payment_after == payment_before
        assert payment_after["kind"] == "constraint" and payment_after["value"]["cost"] == 1
        if expected:
            assert payment_after["value"] == {"cost": 1, "task": m.record("task.0.8")["revision"],
                                              "ban": ban["revision"], "audit": evidence["revision"]}
            assert m.record("link")["dependencies"] == {audit: evidence["revision"],
                                                       "task.0.8": m.record("task.0.8")["revision"]}
        if reused:
            assert payment_after["value"]["audit"] == initial["revision"] < ban["revision"]
            assert payment_after["value"]["ban"] is None
            assert evidence["revision"] > ban["revision"] and evidence["value"] == initial["value"]
        assert m.audit()["strict"] == (mode == "FULL")
        return dict(case=case, mode=mode, prior_audit=initial, ban=ban,
                    paid_after_ban=case != "replay-entire-pair", submitted=evidence,
                    payment_before=payment_before, payment_after=payment_after,
                    observed_release=released, expected_new_id_and_payment=expected,
                    link=m.record("link"), strict=m.audit()["strict"])


if __name__ == "__main__":
    (ROOT / "reissue").mkdir(exist_ok=False)
    minimal, extra = [], []
    for mode in ("RULES", "FULL"):
        for case in ("unchanged", "same-key", "new-key", "new-audit"):
            row = attempt(mode, case)
            assert row["observed_release"] == row["expected_release"], (mode, case)
            with Memory(ROOT / "reissue" / mode / case, mode, page_size=2) as m:
                assert bool(m.get("ban.0.0")) == (case != "new-audit")
                assert m.audit()["strict"] == (mode == "FULL")
                if case == "new-audit":
                    proof = m.record("spent.audit.0.8")
                    assert proof["value"] == {"task": m.record("task.0.8")["revision"],
                                              "audit": row["incoming"]["revision"], "cost": 1,
                                              "ban": row["ban_revision"]}
                    row["fresh_stamp"] = proof
                    assert row["audit_count"] == 2 and row["incoming"]["value"]["task"] == "0.8"
                    assert m.record("link")["dependencies"] == {
                        "task.0.8": proof["value"]["task"], "audit.0.8": proof["value"]["audit"]}
            minimal.append(row)
        for case in ("replay-entire-pair", "replace-task", "replace-audit", "new-audit",
                     "retired-after-ban", "retired-before-ban"):
            extra.append(edge(mode, case))
    for row in minimal + extra:
        print(row["mode"], row["case"], "release" if row["observed_release"] else "blocked")
    for mode in ("RULES", "FULL"):
        rows = [r for r in extra if r["mode"] == mode]
        assert [r["observed_release"] for r in rows] == [False, False, False, True, False, False]
    summary = dict(patch=PATCH, original=ORIGINAL, prior_script=PRIOR,
                   test=digest(Path(__file__)), python=platform.python_version(),
                   product=continuum_next.__version__, minimal=minimal, extra=extra)
    save(ROOT / "checks.json", summary)
    assert read(ROOT / "checks.json") == summary
    print("checks.json", digest(ROOT / "checks.json"))
