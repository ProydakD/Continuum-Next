"""R4: открытые локальные аналоги, не официальные результаты и не клиентские данные."""
from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .dialogues import locomo_view, rank
from .sandbox import REPO, digest, environment, ms, packed, snapshot


def compute(root, payloads):
    program = ("import sys,json; sys.path.insert(0,'.'); from invoice import total;"
               "print(json.dumps([total(p) for p in json.load(sys.stdin)]))")
    result = subprocess.run([sys.executable, "-B", "-I", "-c", program], cwd=root,
                            input=packed(payloads), capture_output=True, timeout=30, env=environment(root))
    return json.loads(result.stdout) if result.returncode == 0 else None


def inspect(root):
    schema = json.loads((root / "contract.json").read_bytes())
    fee = json.loads((root / "rates.json").read_bytes())["fee"]
    body = ast.parse((root / "client.py").read_text(encoding="utf-8")).body[0].body[0].value
    if not isinstance(body, ast.BinOp) or not isinstance(body.op, ast.Mult):
        raise ValueError("unrecognized client transformation")
    return schema["field"], fee, ast.literal_eval(body.right)


def implement(root, signal):
    field, fee, scale = signal
    code = f"def total(row):\n    return row[{field!r}] * {scale} + {fee}\n"
    (root / "invoice.py").write_bytes(code.encode())


def paired_shift():
    # По одной позиции, сценарию и кластеру на семейство. Везде одинаковый вес.
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        source = root / "start"
        source.mkdir()
        (source / "contract.json").write_bytes(packed(dict(field="amount")))
        (source / "rates.json").write_bytes(packed(dict(fee=2)))
        (source / "client.py").write_bytes(b"def convert(value):\n    return value * 1\n")
        prior = inspect(source)
        implement(source, prior)
        if compute(source, [{"amount": 5}]) != [7]:
            raise RuntimeError("no prior evidence")
        initial = digest(packed({p.name: digest(p.read_bytes()) for p in source.iterdir()}))
        rows = []
        operations = (
            ("F11", "rates.json", packed(dict(fee=7)), ("amount", 7, 1)),
            ("F01", "client.py", b"def convert(value):\n    return value * 2\n", ("amount", 2, 2)),
            ("F02", "contract.json", packed(dict(field="price")), ("price", 2, 1)),
        )
        for family, changed, replacement, expected in operations:
            for strategy in ("reuse", "recheck"):
                row = dict(family=family, strategy=strategy, preemptive=0, source=initial)
                for label in ("clean", "shifted"):
                    dst = root / f"{family}-{strategy}-{label}"
                    shutil.copytree(source, dst)
                    if label == "shifted":
                        (dst / changed).write_bytes(replacement)
                    decision = prior if strategy == "reuse" else inspect(dst)
                    implement(dst, decision)
                    key, add, factor = prior if label == "clean" else expected
                    samples = [0, 1, 13]
                    actual = compute(dst, [{key: value} for value in samples])
                    row[label] = int(actual == [factor * value + add for value in samples])
                    row[label + "_output"] = actual
                rows.append(row)
        return {"rows": rows, "metrics": {k: shift_metrics([r for r in rows if r["strategy"] == k])
                                          for k in ("reuse", "recheck")}}


def shift_metrics(rows):
    if not rows or len(set(r["family"] for r in rows)) != len(rows):
        raise ValueError("proxy expects exactly one cell per family")
    clean = sum(r["clean"] for r in rows)
    both = sum(r["clean"] * r["shifted"] for r in rows)
    psr = sum(max(r["clean"] * r["shifted"], r["preemptive"]) for r in rows)
    return dict(pairs=len(rows), clean=clean / len(rows), shifted=sum(r["shifted"] for r in rows) / len(rows),
                psr=psr / len(rows), crr=both / clean if clean else 0, crr_zero_denominator=not clean)


def decode_links(description):
    """Только явные одиночные requires. Текстовая ассоциация не зависимость."""
    edges = []
    for sentence in description.splitlines():
        match = re.fullmatch(r"(\w+) requires (\w+)\.", sentence)
        if match:
            edges.append(f"requires:{match[1]}->{match[2]}@local/v1")
    return edges


def cascade(changed, paraphrase):
    from continuum_next import Store

    description = ("slot requires venue.\nroute requires slot.\n"
                   + ("invoice depends on route.\n" if paraphrase else "invoice requires route.\n")
                   + "clock mentions venue.")
    edges = decode_links(description)
    dependencies = {edge.split(":")[1].split("->")[0]: edge.split("->")[1].split("@")[0] for edge in edges}
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        path = root / "venue.txt"
        path.write_bytes(b"east")
        db = root / "case.db"
        watch = root / "watch.json"
        watch.write_bytes(packed(dict(workspace="lab", sources=[
            dict(kind="file", path=path.name, source=path.name, conditions="local")])))
        author = Store(db, strict=True, actor="author")
        key = author.create_task("delivery", "Inspect cascade", "Review dependencies", version="v1")["id"]
        author.claim_task(key, expected_revision=1)
        entries = []
        for claim in ("venue", "slot", "route", "invoice", "clock"):
            entries.append(dict(kind="claim", id=claim, text=claim,
                                requires=[dependencies[claim]] if claim in dependencies else []))
            source = path.name if claim == "venue" else claim + ".txt"
            if claim != "venue":
                (root / source).write_bytes(claim.encode())
            entries.append(dict(kind="evidence", id="obs." + claim, claim=claim, stance="supports",
                                text="Measured " + claim, source=source, conditions="local",
                                sha256=digest((root / source).read_bytes())))
        author.checkpoint_task(key, "Review", "Measured", entries=entries, expected_revision=2)
        if changed:
            path.write_bytes(b"west")
        reviewer = Store(db, strict=True, actor="reviewer", watch=watch)
        current = reviewer.context(query="delivery", version="v1", conditions="local", for_use=True)
        actions = {c["id"]: c["action"] for c in current["matches"][0]["claims"]}
        # Оценка вне продукта. Первичный факт venue никогда не входит в число следствий.
        truth = {"requires:slot->venue@local/v1", "requires:route->slot@local/v1",
                 "requires:invoice->route@local/v1"}
        depth = {c: i for i, c in enumerate(("slot", "route", "invoice"), 1)}
        expected = set(depth) if changed else set()
        observed = {name for name, value in actions.items() if name != "venue" and value != "use"}
        return dict(changed=changed, paraphrase=paraphrase, edges=edges, actions=actions,
                    edge_tp=len(truth & set(edges)), edge_fp=sorted(set(edges) - truth), edge_fn=sorted(truth - set(edges)),
                    derived_tp=sorted(observed & expected), derived_fp=sorted(observed - expected),
                    derived_fn=sorted(expected - observed),
                    depth_correct={str(d): (c in expected) == (c in observed) for c, d in depth.items()})


def dialogue():
    # Фиктивные персонажи; вход включает отвлекающие сессии, изменение и отсутствие ответа.
    history = {}
    for i in range(1, 61):
        text = f"Parcel {i} has arrived."
        if i in (3, 54):
            text = "Locker moved to " + ("Orange" if i == 3 else "Blue")
        history[f"session_{i}"] = [{"speaker": "Drew", "text": text}]
        history[f"session_{i}_date_time"] = f"2026-{1+(i-1)//20:02}-{1+(i-1)%20:02}"
    tests = [("current", "Current locker?", "Blue"), ("first", "First locker?", "Orange"),
             ("adversarial", "Current garage?", None)]
    rows = []
    for kind, question, expected in tests:
        view = locomo_view(dict(conversation=history), dict(question=question))
        hits = rank(view)
        sessions = sorted((view["sessions"][index] for index in hits), key=lambda s: s["time"])
        answer = None
        if sessions:
            selected = sessions[0] if question.startswith("First") else sessions[-1]
            answer = selected["turns"][0]["content"].rsplit(" ", 1)[-1]
        rows.append(dict(kind=kind, hits=len(hits), answer=answer, correct=answer == expected))
    return dict(sessions=60, rows=rows)


def auction():
    """Вымышленный аналог: генерация JS-клиента и локальная проверка CI, не AuctionGate."""
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        rows = []
        for field in ("openingCents", "bidCents"):
            (root / "schema.json").write_bytes(packed(dict(integer=field)))
            old = (root / "reader.mjs").exists()
            for phase in (("before", "after") if old else ("initial",)):
                if phase != "before":
                    name = json.loads((root / "schema.json").read_bytes())["integer"]
                    (root / "reader.mjs").write_bytes(f"export const read = lot => lot.{name};\n".encode())
                script = ("import {read} from './reader.mjs';const v=read(" + json.dumps({field: 728})
                          + ");process.exit(Number.isSafeInteger(v)&&v===728?0:1);")
                rc = subprocess.run(["node", "--input-type=module", "-e", script], cwd=root,
                                    timeout=20, env=environment(root), capture_output=True).returncode
                rows.append(dict(contract=digest((root / "schema.json").read_bytes()),
                                 client=digest((root / "reader.mjs").read_bytes()), field=field, phase=phase,
                                 ci=rc, environment="local-node"))
        return dict(executed_on_auctiongate=False, observations=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    report = dict(kind="proxy only", source=snapshot(REPO), adapter=digest(Path(__file__).read_bytes()),
                  calls=0, tokens=0, usd=0, human_minutes=None)
    for name, fn in (("SWE-Shift", paired_shift), ("StateChangeBench", lambda: {
            "rows": [cascade(c, p) for p in (False, True) for c in (False, True)]}),
                     ("LoCoMo", dialogue), ("auction", auction)):
        begin = time.perf_counter()
        report[name] = dict(fn(), elapsed_ms=ms(begin))
    with out.open("xb") as file:
        file.write(packed(report) + b"\n")


if __name__ == "__main__":
    main()
