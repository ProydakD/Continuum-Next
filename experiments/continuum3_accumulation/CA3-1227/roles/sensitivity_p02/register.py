"""Подготовить независимые проверки и привязки SHA, ничего не выполнять."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit as a


def human():
    tests = defaultdict(list)
    for line in (a.PRIVATE / "human.txt").read_text(encoding="utf8").splitlines():
        index, group, expected, sql, *extra = line.split("|")
        check = {"group": group, "expect": expected, "sql": sql.replace(r"\n", "\n")}
        for arg in extra:
            k, val = arg.split("=", 1)
            assert k in ("configs", "type", "anchor", "fixed")
            check[k] = json.loads(val) if k in ("anchor", "configs") else val
        assert group in ("goal", "guard", "keep", "aux")
        tests[int(index)].append(check)
    assert list(tests) == a.QUEUE
    assert all(any(c["group"] == "goal" for c in suite) for suite in tests.values())
    return tests


def tests_for(spec, probes):
    dialect = spec["dialect"]
    tests = []
    example = {"dialect": dialect}
    if spec.get("rule"):
        example.update(rule=spec["rule"], configs=spec.get("configs", {}))
    for item in probes:
        tests.append(example | item)
    if not spec.get("rule"):
        sibling = "postgres" if dialect == "ansi" else "ansi"
        for idx, text in enumerate(spec["positive"]):
            if isinstance(text, dict):
                text = text["sql"]
            # Изменить только первый глагол, не править идентификаторы, строки, шаблоны и литералы.
            changed = re.sub(r"^(\(*)([A-Za-z]+) ", lambda m: m[1]+m[2].swapcase()+"\n", text)
            assert changed != text
            tests.append(dict(group="layout", expect="accept", sql=changed, dialect=dialect))
            if idx == 0:
                tests.append(dict(group="broken", expect="reject", sql=text+"\n(", dialect=dialect))
                tests.append(dict(group="sibling", expect="observe", sql=changed, dialect=sibling))
        if dialect == "soql":
            good, bad = "SELECT Id FROM Account WHERE Id = 42", "SELECT Id FROM Account WHERE Id ="
        else:
            good, bad = "SELECT qty + 1 AS next_qty FROM sales", "SELECT qty + FROM sales"
        tests.append(dict(group="basic", expect="accept", sql=good, dialect=dialect))
        tests.append(dict(group="malformed", expect="reject", sql=bad, dialect=dialect))
    elif not spec.get("projection"):
        for t in spec["positive"]:
            expected = "fixed" if t["state"] == "fix" else t["state"]
            check = example | dict(group="layout", expect=expected, sql="\n" + t["sql"])
            if "fixed" in t:
                check.update(fixed="\n" + t["fixed"])
            tests.append(check)
    assert tests
    return tests


def script(tests):
    return "CASES = " + repr(tests) + "\n" + (a.HERE / "inside.py").read_bytes().decode("utf8")


def seal():
    suites = human()
    out = []
    for i in range(1,201):
        card, spec, _ = a.check_binding(i)
        suite = tests_for(spec, suites.get(i, []))
        assert not any(c["sql"] in [v if isinstance(v,str) else v["sql"] for v in spec["positive"]] and
                       c.get("configs", {}) == spec.get("configs", {}) for c in suite)
        payload = script(suite).encode()
        assert len(payload) < 131072
        a.fixed(a.PRIVATE / "suites" / f"{i:03}.json", a.encode(suite))
        out.append(dict(step=i, selected=i in a.QUEUE, task=card["task"], judge=card["judge"],
                        snapshot=card["snapshot"], visible=card["visible"], suite=a.sha(a.encode(suite)),
                        script=a.sha(payload), goals=[[t["group"], t["expect"]] for t in suite]))
    a.fixed(a.HERE / "registry.jsonl", b"".join(map(a.encode, out)))
    proof = dict(plan=a.PLAN, bridge=a.VERSION, human=a.sha((a.PRIVATE / "human.txt").read_bytes()),
                 files={p:a.sha((a.HERE/p).read_bytes()) for p in
                        ["registry.jsonl","coverage.jsonl","inside.py","audit.py","register.py"]})
    path = a.HERE / "sealed.json"
    if not path.exists():
        a.fixed(path, a.encode(proof | {"utc":datetime.now(timezone.utc).isoformat()}))
    stored = json.loads(path.read_bytes())
    del stored["utc"]
    assert stored == proof
    print(a.sha(path.read_bytes()), Counter(g[0] for r in out for g in r["goals"]))


if __name__ == "__main__":
    seal()
