"""Последовательные прогоны только S, эталона и синтетических вариантов."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit as a
from register import human, script, tests_for

SEAL = "d7f1de7209ef6487871cf43fd03ec65d211f082b368f0b8bb4b738aaaa8a8bbc"
VALID = {
    "accept","reject","unparsed","empty","loss","unexpected","clean","changed","warning",
    "typed","anchored","displaced","fixed","different","unfixed",
}
ORDER = a.QUEUE + [n for n in range(1,201) if n not in a.QUEUE]


def utc():
    return datetime.now(timezone.utc).isoformat()


def verify():
    raw = (a.HERE / "sealed.json").read_bytes()
    assert a.sha(raw) == SEAL
    for name, check in json.loads(raw)["files"].items():
        assert a.sha((a.HERE / name).read_bytes()) == check
    return a.table(a.HERE / "registry.jsonl")


REGISTRY = verify()


def material(i):
    card, spec, _ = a.check_binding(i)
    reg = REGISTRY[i - 1]
    assert reg["step"] == i and all(reg[k] == card[k] for k in ("task", "judge", "visible", "snapshot"))
    raw = (a.PRIVATE / "suites" / f"{i:03}.json").read_bytes()
    assert a.sha(raw) == reg["suite"]
    # repr(code) зафиксирован в порядке создания; JSON для хранения отсортирован.
    cases = tests_for(spec, human().get(i, []))
    assert json.loads(raw) == cases
    assert reg["goals"] == [[t["group"], t["expect"]] for t in cases]
    text = script(cases)
    assert a.sha(text.encode()) == reg["script"]
    return card["key"], text


def check(i, edits, expected_sha):
    key, text = material(i)
    assert a.replacements(edits) == expected_sha
    a.bridge._validate(a.bridge._card(key)[1], edits)
    result = a.bridge.check(key, edits, text)
    lines = [line[5:] for line in result["output"].splitlines() if line.startswith("DIAG:")]
    observed = None
    if result["ok"] and len(lines) == 1:
        try:
            values = json.loads(lines[0])
            if (isinstance(values, list) and len(values) == len(REGISTRY[i-1]["goals"])
                and all(isinstance(v, str) and (v in VALID or re.fullmatch("error:[a-zA-Z_]{1,60}", v))
                        for v in values)):
                observed = [v if v in VALID else "error" for v in values]
        except (ValueError, RecursionError):
            pass
    return dict(edit=expected_sha, script=REGISTRY[i-1]["script"], observed=observed,
                output_sha256=a.sha(result["output"].encode()))


def once(i, variant, edits, edit_sha, original, path, binding):
    stamp = utc()
    t = time.monotonic()
    key, _ = material(i)
    assert a.replacements(edits) == edit_sha
    header = dict(step=i, variant=variant, original=original, binding=binding,
                  edit=edit_sha, script=REGISTRY[i-1]["script"], judge=REGISTRY[i-1]["judge"])
    if path.exists():
        receipt = json.loads(path.read_bytes())
        assert all(receipt[k] == v for k,v in header.items())
        return receipt
    if original:
        outcome = a.bridge.judge(key, edits)
    else:
        outcome = check(i, edits, edit_sha)
    row = header | dict(result=outcome, utc=stamp, ms=round(1000*(time.monotonic()-t)))
    a.fixed(path, a.encode(row))
    print(i, variant, "judge" if original else "check", outcome.get("reason", outcome.get("observed")),
          row["ms"], flush=True)
    return row


def pair(i, repeat):
    root = a.HERE / "receipts" / ("pairs" if not repeat else "replicated")
    for variant, edits in (("parent", {}), ("reference", a.reference(i))):
        digest = a.witness(i,variant)["trial"]["edit"]
        once(i, variant, edits, digest, False, root / f"{i:03}-{variant}.json", SEAL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, nargs="+")
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--sample", action="store_true")
    args = parser.parse_args()
    for i in args.steps or (a.QUEUE if args.sample else ORDER):
        pair(i,args.repeat)
