"""Переносится бинарное отношение между ответами, а не сами ответы."""
from collections import Counter
import json
from pathlib import Path
import tempfile

from continuum_next import Store, cli
from continuum_next.compact import expand_context
from continuum_next.ledger import canonical


def fixture(path, transfer, variant):
    writer = Store(path, actor="reader")
    key = writer.create_task("test", "measure", "start", version="v1")["id"]
    writer.claim_task(key, expected_revision=1)
    entries = []
    for i in range(16):
        good = i % 2 == 0
        word = "visible" if good else "masked"
        text = word + ("Ж🌍" * 250 if word == variant else "")
        parent = ["c"+str(i-2)] if transfer and i > 1 and i % 6 > 1 else []
        entries.append(dict(kind="claim", id=f"c{i}", text=text, requires=parent))
        if good:
            entries.append(dict(kind="evidence", id=f"e{i}", text="observed", claim=f"c{i}",
                                source=f"s{i}", version="r1", conditions="local", stance="supports"))
    writer.checkpoint_task(key, "go", "done", expected_revision=2, entries=entries)
    return writer, key


def observe(item, transfer, budget, filtered):
    store, key = item
    if transfer:
        args = ["--json", "--db", str(store.path), "context", "--task", key, "--max-bytes", str(budget),
                "--conditions", "local", "--fit-compact"]
        result = cli.execute(cli.parser().parse_args(args + (["--for-use"] if filtered else [])))
        assert len(canonical(result).encode()) <= budget
        result = expand_context(result)
    else:
        result = store.context(task_id=key, conditions="local", max_bytes=budget, for_use=filtered)
    claims = result["matches"][0]["claims"]
    return [(row["id"], row.get("action"), row.get("usable")) for row in claims], "masked" in canonical(result)


def compare(work, transfer):
    variants = [fixture(work / f"{transfer}-{name}.db", transfer, name) for name in ("base", "masked", "visible")]
    scores = Counter()
    for budget in (2048, 3072, 4096, 6144, 8192, 12288):
        (base, a), (hidden, b), (shown, c) = [observe(v, transfer, budget, True) for v in variants]
        raw, changed = [observe(v, transfer, budget, False)[0] for v in variants[:2]]
        scores["comparisons"] += 1
        scores["invariant"] += base == hidden
        scores["marker_visible"] += a or b or c
        scores["visible_changed"] += base != shown
        scores["unfiltered_changed"] += raw != changed
        scores["actions_use"] += sum(row[1] == "use" for row in base)
        scores["actions_recheck"] += sum(row[1] == "recheck" for row in base)
    return scores


with tempfile.TemporaryDirectory() as work:
    print(json.dumps(dict(store=compare(Path(work), False), cli=compare(Path(work), True))))
