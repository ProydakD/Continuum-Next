"""I: изолированные траектории. Адаптация trajectory_engine.run_step из Transfer4."""

from gzip import GzipFile
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import json

from .policy import ARMS, Policy
from .prefix import restore
from .protocol import canonical, checksum, fingerprint, index, save


def run_step(policy, step, read_channel, commitment):
    # Политика не получает callback, следующие шаги и маркировку судьи.
    plan = policy.decide(step)
    commitment.update(canonical(plan))
    first = plan[0]
    checks = []
    actual = 0
    evidence = None
    if step["allowed"] and type(first) is int and first in (0, 1):
        for probe in (first, 1-first):
            result = read_channel(probe)
            actual += step["prices"][probe]
            checks.append(result)
            if result == "fresh":
                evidence = probe
                break
            if result not in ("empty", "timeout"):
                raise ValueError("invalid observation")
    # Только что оплаченное свидетельство текущего объекта, а не прогноз.
    action = evidence if step["allowed"] else None
    penalty = actual if action is not None or not step["allowed"] else sum(step["prices"])
    update = policy.observe(step, action)
    return (*plan, checks, action, actual, penalty, update)


def trajectory(arm, history, steps, responses):
    policy = Policy(arm, history)
    commitment = sha256()
    trace = []
    for step, pair in zip(steps, responses, strict=True):
        trace.append(run_step(policy, step, pair.__getitem__, commitment))
    return dict(trace=trace, commitment=commitment.hexdigest())


def run(worlds, out):
    manifest, offsets = index(worlds, out)
    started = perf_counter_ns()
    receipts = []
    raw = out / "raw.jsonl.gz"
    with (worlds.open("rb") as source, GzipFile(raw, "xb", compresslevel=2, mtime=0) as writer,
          (out / "memory.jsonl").open("xb") as metrics):
        for project, cases in offsets.items():
            source.seek(next(iter(cases.values())))
            paid = json.loads(source.readline())["visible"]["history"]
            with TemporaryDirectory(dir=out) as directory:
                branches, times = restore(Path(directory), paid, ARMS)
            metrics.write(canonical(dict(project=project, reads=times,
                                         history_sha=fingerprint(paid), cost=sum(h["cost"] for h in paid))) + b"\n")
            for case, offset in cases.items():
                source.seek(offset)
                row = json.loads(source.readline())
                visible = row["visible"]
                if visible["history"] != paid:
                    raise ValueError("calendar changed paid prefix")
                # Цены, видимые разрешения и отложенные ответы общие для всех.
                # Каждая политика создаёт новые локальные индексы и пишет свой log.
                runs = {arm: trajectory(arm, branches[arm], visible["steps"], row["private"]["responses"])
                        for arm in ARMS}
                raw_row = dict(project=project, case=case, row_sha=fingerprint(row),
                               history_sha=fingerprint(paid), runs=runs)
                line = canonical(raw_row)
                writer.write(line + b"\n")
                receipts.append(sha256(line).hexdigest())
    record = dict(manifest_sha=checksum(out / "manifest.json"), projects=manifest["projects"],
                  cases=len(receipts), trajectories=len(ARMS) * len(receipts),
                  runs_sha=fingerprint(sorted(receipts)), raw_sha=checksum(raw),
                  memory_sha=checksum(out / "memory.jsonl"), elapsed_ns=perf_counter_ns()-started)
    save(out / "receipts.json", record)
    return record
