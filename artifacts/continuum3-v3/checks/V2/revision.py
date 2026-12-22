"""Отдельная проверка поправки e/2, без редактирования e/1."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1]


def patched(source):
    patch = (HERE.parent / "revision-e2/evidence.patch").read_bytes()
    if sha256(patch).hexdigest() != "98e3b92e28b8c5e6e2f48c454e1006d381deba905ca716900088d45ae8e1ec84":
        raise ValueError("unexpected patch")
    text = source.decode()
    for hunk in patch.decode().split("\n@@ ")[1:]:
        lines = hunk.splitlines(keepends=True)[1:]
        old = "".join(s[1:] for s in lines if s[0] in " -")
        new = "".join(s[1:] for s in lines if s[0] in " +")
        if text.count(old) != 1:
            raise ValueError("unexpected base")
        text = text.replace(old, new)
    if sha256(text.encode()).hexdigest() != "c967cf0e0c62276683ca6e7d7f6f887c3d87e008c6fcfd1d4f3fdc2d390d41fa":
        raise ValueError("unexpected executor")
    # git apply на Windows при исходной проверке записал CRLF.
    crlf = text.replace("\n", "\r\n").encode()
    if sha256(crlf).hexdigest() != "0595bf3aa5d72619f74120e22624cc6fb9a665158b6ccf63bda4fdde77fc15d5":
        raise ValueError("mismatch with reference CRLF version")
    with TemporaryDirectory(dir=HERE) as folder:
        path = Path(folder) / "executor.py"
        path.write_bytes(text.encode())
        return run_path(str(path))


def check(source, load, eq):
    code = patched(source)
    eq(code["DSL_VERSION"], "e/2")
    plan_for, act = code["refund_plan"], code["execute"]
    graph = load(DATA / "checks/acceptance.json.gz")["data"]["graph"]
    conflict = graph["conflict"]
    tally = dict(matched=0, changed_before_or_after=0, wrong_plan=0, malformed_snapshot=0)
    args = dict(quantity=5, price=40)
    for key, sources in (("contested", ["A"]), ("stale_copy", ["C"]), ("restored", [])):
        state = conflict[key]
        plan = plan_for(state, args=args)
        answer = act(plan, lambda: state, expected_args=args)
        eq(answer["requested"], sources)
        eq(answer["value"], None if sources else 65)
        tally[key] = [answer["action"], answer["requested"], answer["value"]]
    eq(answer["basis"][0]["ref"]["evidence_ids"], ["renewed.A"])
    for key in "ABC":
        for variant in ([], [True], [None], [""], ["abc", "xyz"], [" spaced"], ["x" * 129]):
            malformed = deepcopy(state)
            malformed["nodes"][key]["ref"]["evidence_ids"] = variant
            blocked = act(plan_for(malformed, args=args), lambda: malformed, expected_args=args)
            eq([blocked["action"], blocked["requested"], blocked["basis"]], ["RECHECK", [key], []])
            tally["malformed_snapshot"] += 1
        changed = deepcopy(state)
        changed["nodes"][key]["ref"]["evidence_ids"] = ["other." + key]
        for first, last in ((changed, state), (state, changed)):
            stream = iter([first, last])
            blocked = act(plan, lambda: next(stream), expected_args=args)
            eq([blocked["action"], blocked["phase"], blocked["requested"], blocked["basis"]],
               ["RECHECK", "before" if first is changed else "after", [key], []])
            tally["changed_before_or_after"] += 1
        bad = plan_for(changed, args=args)
        blocked = act(bad, lambda: state, expected_args=args)
        eq([blocked["action"], blocked["requested"], blocked["basis"]], ["RECHECK", [key], []])
        tally["wrong_plan"] += 1
    for split in ("open", "selection"):
        for i in range(8):
            trial = load(DATA / split / f"records/reader-{i:02}.json.gz")["data"]
            state = trial["snapshot"]
            for name in ("R2", "R3", "R4"):
                old = trial["arms"][name]
                args = json.loads(old["input"])["args"]
                plan = plan_for(state, ids=old["plan"]["ids"], args=args)
                eq(plan, dict(old["plan"], dsl="e/2"))
                eq(act(plan, lambda: state, expected_args=args), old["action"])
                tally["matched"] += 1
    return tally
