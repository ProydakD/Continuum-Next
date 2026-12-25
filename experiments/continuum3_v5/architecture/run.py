"""Управление дочерними процессами и побайтовая сверка с последовательной спецификацией."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from .reference import canonical, digest, expected

PREFIX = __package__.rpartition(".")[0]
ENGINES = {"FULL": "memory", "SQL": "sql"}
PYTHON = [sys.executable, "-B", "-X", "utf8", "-m"]
CLOCK = time.perf_counter_ns


def engine(branch):
    return ".".join(filter(None, (PREFIX, ENGINES[branch])))


def capture(args, commands, code=0):
    data = canonical(commands)
    start = CLOCK()
    run = subprocess.run(PYTHON + args, input=data, capture_output=True)
    if run.returncode != code or run.stderr:
        raise RuntimeError(f"{args[0]} returned {run.returncode}: {run.stderr.decode()}")
    if code != 0:
        if run.stdout:
            raise RuntimeError("unexpected acknowledgement")
        return dict(exit=code)
    return json.loads(run.stdout), start


def segment(branch, path, commands):
    result, start = capture([__package__ + ".worker", engine(branch), str(path)], commands)
    metrics = result["stats"]
    metrics["startup_ns"] = metrics.pop("ready") - start
    return metrics, result["answers"]


def exact(answers, oracle):
    mark = CLOCK()
    for i, (actual, required) in enumerate(zip(answers, oracle), 1):
        if canonical(actual) != canonical(required):
            return dict(index=i, actual=actual, required=required), CLOCK() - mark
    if len(answers) != len(oracle):
        return dict(index=min(len(answers), len(oracle)) + 1,
                    actual_count=len(answers), required_count=len(oracle)), CLOCK() - mark
    return None, CLOCK() - mark


def chunks(commands):
    packet = []
    for command in commands:
        if command["op"] == "reopen":
            yield packet
            packet = []
        else:
            packet.append(command)
    yield packet


def measure(branch, flow, oracle):
    with TemporaryDirectory(dir=".") as scratch:
        path = Path(scratch) / "journal.db"
        metrics = []
        replies = []
        for batch in chunks(flow):
            part, answers = segment(branch, path, batch)
            metrics.append(part)
            replies.extend(answers)
        failure, verifier_ns = exact(replies, oracle)
        physical, _ = capture([__package__ + ".worker", "inspect", str(path)], [])
        if physical["integrity"] != [["ok"]] or physical["wal"] != "wal":
            failure = failure or dict(physical=physical)
        # За пределами процесса — подготовка внешнего потока, IPC и независимая оценка.
        # Перезапуск платит за новый интерпретатор и загрузку модулей вплоть до готовности.
        elapsed = sum(m["elapsed_ns"] for m in metrics) + sum(m["startup_ns"] for m in metrics[1:])
        cpu = sum(m["cpu_ns"] for m in metrics) + sum(m["startup_cpu_ns"] for m in metrics[1:])
        return dict(branch=branch, segments=metrics, elapsed_ns=elapsed, cpu_ns=cpu, physical=physical,
                    answers=len(replies), reply_sha256=digest(replies), step_sha256=[digest(x) for x in replies],
                    verifier_ns=verifier_ns, failure=failure)


CONTEXT = dict(scope="shop", version="v1", conditions="prod")
SELECT = dict(op="select", **CONTEXT, keys=["pay", "ship", "ban", "date", "amount", "absent"])
IMPACT = dict(op="impact", scope="shop", key="amount")
AUDIT = dict(op="audit")
REOPEN = dict(op="reopen")


def put(i, key, requires=(), **kw):
    return dict(op="put", id=f"o{i}", key=key, **CONTEXT, source=f"probe{i}", source_version=f"r{i}",
                payload={"value": i}, requires=list(requires)) | kw


def withdraw(i, target):
    return dict(op="withdraw", id=f"w{i}", target=target, reason="schema changed")


def open_example():
    amount = put(1, "amount", payload={"type": "int"})
    first = [amount, put(2, "pay", ["amount"]), put(3, "ship", ["amount"]),
             put(4, "date"), put(5, "ban"), put(6, "amount", conditions="test"),
             put(7, "amount", scope="other")]
    change = withdraw(8, "o1")
    return [*first, SELECT, IMPACT, change, REOPEN, dict(op="changes", after=0, limit=3),
            dict(op="changes", after=3, at=8, limit=3), dict(op="changes", after=6, at=8, limit=3),
            dict(op="changes", cursor=7), SELECT | dict(at=7), SELECT, IMPACT, amount, change, SELECT,
            SELECT | dict(conditions="test"), SELECT | dict(scope="other"),
            put(9, "amount"), put(10, "amount"), SELECT, withdraw(11, "o9"), SELECT,
            SELECT | dict(version="v2"), dict(op="facts", key="amount"), dict(op="history"),
            REOPEN, SELECT, SELECT | dict(at=8), AUDIT]


def durability(output):
    """Отдельный барьер до замеров: не проверяет отключения питания."""
    flow = open_example()
    oracle = expected(flow)
    results = dict(commands=flow, expected=oracle, examples={}, interruptions=[])
    prefix = flow[:7]
    event = withdraw(8, "o1")
    for branch in ENGINES:
        proof = measure(branch, flow, oracle)
        results["examples"][branch] = proof
        if proof["failure"]:
            raise ValueError(f"{branch} open: {proof['failure']}")
        for phase, code in (("before", 71), ("after", 72)):
            with TemporaryDirectory(dir=".") as tmp:
                path = Path(tmp) / "journal.db"
                _, saved = segment(branch, path, prefix)
                if exact(saved, expected(prefix))[0]:
                    raise ValueError("invalid acknowledged prefix")
                outcome = capture([engine(branch) + ".crash", str(path), phase], event, code)
                checks = [dict(op="changes"), AUDIT, SELECT, SELECT | dict(at=7), IMPACT,
                          event, event, dict(op="changes"), SELECT, AUDIT]
                prior = prefix if phase == "before" else [*prefix, event]
                required = expected(prior + checks)[len(prior):]
                stats, observed = segment(branch, path, checks)
                mismatch, _ = exact(observed, required)
                results["interruptions"].append(dict(
                    branch=branch, phase=phase, acked=len(prefix), **outcome, checks=checks,
                    observed=observed, expected=required, failure=mismatch,
                    cold_start_ns=stats["startup_ns"], restore_ns=stats["open_ns"] + stats["nanos"][0]))
                if mismatch:
                    raise ValueError(f"{branch} {phase}: {mismatch}")
    write_json(output / "durability.json", results)
    print("Durability: examples equal, 4 interruptions verified", flush=True)


def write_json(path, obj):
    with path.open("xb") as file:
        file.write(canonical(obj) + b"\n")


def calibrate(output, panels):
    durability(output)
    for size in (128, 512, 4096):
        path = panels / f"dev-{size}.jsonl"
        mark = CLOCK()
        commands = [json.loads(line) for line in path.read_bytes().splitlines()]
        # Не менять вход SQL; отдельная окончательная сверка префикса после закрытия.
        commands.extend([REOPEN, *(dict(op="changes", after=i, limit=100, at=size)
                                   for i in range(0, size, 100)), AUDIT])
        reference_start = CLOCK()
        oracle = expected(commands)
        prepared = CLOCK()
        profile = dict(prep_ns=reference_start - mark, oracle_ns=prepared - reference_start,
                       input_sha256=digest(commands), oracle_sha256=digest(oracle),
                       counts=Counter(c["op"] for c in commands))
        write_json(output / f"cal-{size}.json", profile)
        for branch in (("SQL", "FULL") if size != 512 else ("FULL", "SQL")):
            print(f"Starting dev-{size} {branch}", flush=True)
            result = measure(branch, commands, oracle)
            write_json(output / f"cal-{size}-{branch}.json", result)
            if result["failure"]:
                raise ValueError(f"mismatch {branch} {result['failure']}")
            print(f"{branch}: {result['answers']} answers, {result['elapsed_ns']/1e9:.4f}s", flush=True)
