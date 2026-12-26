"""Контракт, аварийное завершение, повторная выдача и регрессии строгого Store."""

import argparse
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns as clock
from types import SimpleNamespace
from unittest.mock import patch

from ..memory import Journal, provenance
from ..memory.crash import run as crash
from ..memory.recovery import BASE, FEE, WITHDRAW, SELECT, snapshot
from ..oracle import Journal as Spec
from .prototype import Optimized
from .streams import canonical, digest


def replay_clients(db, wheel):
    log = []
    judge = Spec()
    with Optimized(db, wheel=wheel) as first:
        def execute(client, item):
            write = item["op"] in ("put", "withdraw")
            expected = (judge.apply if write else judge.query)(item)
            observed = (client.apply if write else client.query)(item)
            log.append(dict(step=len(log), hash=digest(item), action=item, result=observed,
                            expected=digest(expected), violations=[] if observed == expected else ["reply"]))
            if canonical(observed) != canonical(expected):
                raise RuntimeError("answer diverged")

        for cmd in (BASE, FEE, SELECT, SELECT, {**SELECT, "version": "v2"},
                    {**SELECT, "conditions": "sandbox"}):
            execute(first, cmd)
        with Journal(db, wheel=wheel) as other:
            execute(other, WITHDRAW)
        for cmd in (SELECT, {**SELECT, "cursor": 2}, {**SELECT, "at": 2},
                    {**BASE, "id": "new", "source": "probe2", "source_version": "r2"},
                    SELECT, {**SELECT, "at": 3}, dict(op="facts", source="schema"),
                    dict(op="facts", source="probe2"), dict(op="history", source_version="r1")):
            execute(first, cmd)
        # Отказ после работы штатного индекса, до COMMIT. Изменённый в памяти
        # префикс нельзя переиспользовать после отката транзакции.
        update = first.store._append
        def reject(*args, **kwargs):
            update(*args, **kwargs)
            raise RuntimeError("intentional rollback")
        event = {**WITHDRAW, "id": "w2", "target": "new"}
        with patch.object(first.store, "_append", reject):
            try:
                first.apply(event)
            except RuntimeError as err:
                if str(err) != "intentional rollback":
                    raise
            else:
                raise RuntimeError("rollback not triggered")
        if first.store.prefix is not None or first.store.pending is not None:
            raise RuntimeError("stale projection survived rollback")
        for cmd in (SELECT, dict(op="audit"), event, event, SELECT, dict(op="audit")):
            execute(first, cmd)
        for wrong in ({**BASE, "source": "changed"}, {**FEE, "id": "bad", "requires": []}):
            try:
                first.apply(wrong)
            except ValueError as err:
                log.append(dict(step=len(log), hash=digest(wrong), action=wrong, rejection=str(err), violations=[]))
            else:
                raise RuntimeError("accepted stale/invalid mutation")
        execute(first, dict(op="audit"))
        return dict(events=log, metrics=first.metrics(), rollback="intentional rollback")


def interruption(db, wheel, phase, event):
    prefix = [BASE] if event["op"] == "put" else [BASE, FEE]
    with Optimized(db, wheel=wheel) as writer:
        for item in prefix:
            writer.apply(item)
    args = [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".controls",
            "--crash", phase, "--db", str(db)]
    if wheel:
        args += ["--wheel", str(wheel)]
    child = subprocess.run(args, input=canonical(event), capture_output=True, timeout=180)
    after = phase == "after"
    if child.returncode != (72 if after else 71) or child.stderr or child.stdout:
        raise RuntimeError(f"boundary status {child.returncode}: {child.stderr.decode()}")
    completed = prefix + [event]
    started = clock()
    with Optimized(db, wheel=wheel) as reader:
        opened = clock() - started
        recovered = snapshot(reader, completed if after else prefix)
        repeat = [reader.apply(event), reader.apply(event)]
        if repeat != [dict(rev=len(completed), repeated=v) for v in (after, True)]:
            raise RuntimeError("idempotency failure")
        restored = snapshot(reader, completed)
    with Optimized(db, wheel=wheel) as fresh:
        if snapshot(fresh, completed) != restored:
            raise RuntimeError("reopen mismatch")
    return dict(phase=phase, action=event, prefix=prefix, exit=child.returncode,
                stdout=child.stdout.decode(), stderr=child.stderr.decode(), recovered=recovered,
                open_ns=opened, retries=repeat, restored=restored, second_open_equal=True)


def strict_store(kit, work, wheel, cls):
    """Используем открытые матрицы как библиотеку, без их загрузчика unpacked-tree."""
    tool_dir = (kit / "tools").resolve(strict=True)
    sys.path.insert(0, str(tool_dir))
    import check_273 as base
    import extra_273 as extra

    for name, value in base.REFERENCES.items():
        if sha256((base.REVIEW / name).read_bytes()).hexdigest() != value:
            raise ValueError("unexpected legacy reference")
    stage = "after" if wheel else "before"
    version = provenance(wheel)["version"]
    if version != base.VERSIONS[stage]:
        raise ValueError("wrong matrix stage")
    package = SimpleNamespace(Store=cls)
    report = dict(stage=stage, version=version, errors=[])
    with patch.object(base, "TemporaryDirectory", partial(TemporaryDirectory, dir=work)):
        base.check_matrix(package, report)
        base.check_previous(package, report)
    rows = []
    for case, reverse in product(extra.CASES, (False, True)):
        with TemporaryDirectory(dir=work) as folder:
            rows.extend(extra.run(extra.profile(package, folder), case, reverse, stage))
    report["extra"] = dict(checks=len(rows), passed=sum(bool(r["ok"]) for r in rows),
                           failures=[r for r in rows if not r["ok"]])
    if len(rows) != 72 or report["extra"]["failures"]:
        report["errors"].append("extra failures")
    return report


def run(out, kit, wheel, native):
    out.mkdir(parents=True, exist_ok=False)
    names = ("check_273.py", "extra_273.py")
    fields = dict(started=datetime.now(timezone.utc).isoformat(), wheel=provenance(wheel),
                  inputs={s: sha256((kit / "tools" / s).read_bytes()).hexdigest() for s in names},
                  prototype=sha256(Path(__file__).with_name("prototype.py").read_bytes()).hexdigest())
    (out / "manifest.json").write_bytes(canonical(fields))
    assignments = [dict(phase=p, event=e) for p, e in product(("before", "after"), (FEE, WITHDRAW))]
    (out / "assignments.jsonl").write_bytes(b"".join(canonical(a) + b"\n" for a in assignments))
    with TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        other = replay_clients(work / "clients.db", wheel)
        (out / "clients.json").write_bytes(canonical(other))
        with (out / "recovery.jsonl").open("xb") as f:
            for n, a in enumerate(assignments):
                r = interruption(work / f"case{n}.db", wheel, **a)
                f.write(canonical(r) + b"\n")
                f.flush()
                print(r["phase"], r["action"]["op"], r["exit"], flush=True)
        if native:
            with Optimized(work / "strict.db", wheel=wheel) as instance:
                cls = type(instance.store)
            report = strict_store(kit, work, wheel, cls)
            (out / "native.json").write_bytes(canonical(report))
            if report["errors"]:
                raise RuntimeError("native regression")
            print("native", report["checks"], report["legacy_272"]["checks"], report["extra"]["checks"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--kit", type=Path)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--crash", choices=("before", "after"))
    parser.add_argument("--db", type=Path)
    ns = parser.parse_args()
    if ns.crash:
        crash(ns.db, ns.crash, ns.wheel, Optimized)
    elif ns.out and ns.kit:
        run(ns.out, ns.kit, ns.wheel, ns.native)
    else:
        parser.error("--out and --kit required")
