"""Открытая сквозная демонстрация. Не добавляет ни одной пары в финал."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from .evidence import digest, read, require, save, wire
from .memory import Memory
from .solver import cache_key_i, evaluate_i, resolve_i
from .synthesis import publish, spec_for
from .trajectory_engine import run_step
from .worlds import generate


class Tariffs:
    """Срез общего журнала. Проверка зависимостей остаётся в том же Store."""
    def __init__(self, ledger):
        self.ledger = ledger

    def keys(self, kind):
        return [k for k in self.ledger.keys(kind) if k.startswith("fee:")]

    def get(self, key):
        return self.ledger.get(key)

    def put(self, *args, **kwargs):
        return self.ledger.put(*args, **kwargs)

    def record(self, key):
        return self.ledger.record(key)

    def revoke(self, key, reason):
        return self.ledger.revoke(key, reason)


def _records():
    public, _ = generate("I", "open", 41224, 0)
    relevant = [e for e in public["episodes"] if e["scope"] == public["scope"] and e["version"] == 1]
    require(len(relevant) == 3, "unexpected open support")
    return spec_for(public), [
        e | {"id": "fee:" + str(i)} for i, e in enumerate(
            sorted(relevant, key=lambda x: public["probes"].index(x["x"])))]


def _reader(packet):
    """Программный читатель без доступа к ответам, процессам модели и журналу."""
    p = packet["rule"]
    if not p:
        return packet["probes"][0]
    value = evaluate_i("tariff", p, packet["x"])
    return next(probe for probe in packet["probes"] if probe["side"] == value % 2)


def _calibration(memory, root, spec, first):
    decision = resolve_i(spec, Tariffs(memory))
    packet = dict(x=[2, 5, 3], rule=decision["rule"], basis=decision["support"], budget=1,
                  probes=[dict(id="p08", side=0, price=1), dict(id="p73", side=1, price=1)])
    require(len(wire(packet)) <= 512, "packet overflow")
    chosen = _reader(packet)
    name = "first" if first else "late"
    save(root / (name + "-commit.json"), dict(input=packet, input_hash=digest(packet), proposal=chosen))
    require(chosen in packet["probes"] and chosen["price"] <= packet["budget"], "invalid selection")
    a, b, c = packet["x"]
    observed = 11 if (a + max(b, c)) % 2 == chosen["side"] else 0
    evidence = dict(id=name, version=1, probe=chosen, measurement=observed, basis=packet["basis"])
    memory.put("sample:" + name, evidence, metadata={"source": "bench", "version": 1})
    if first and memory.mode == "FULL":
        memory.put("derived:pair", {"evidence": name}, kind="rule",
                   dependencies=[cache_key_i(spec), "sample:first"])
    return dict(cost=1, choice=chosen["id"], proof=evidence, solved=observed == 11,
                program_control=True, actual_model_calls=0)


def _segment(memory, root, start, end):
    public, private = generate("III", "open", 41224, 1)
    records = []
    for pos in range(start, end):
        row = run_step(memory, public["tasks"][pos], private["tasks"][pos])
        records.append(dict(row, project="journey", branch=memory.mode,
                            series="open-III", task=public["tasks"][pos]["id"], step=pos + 1))
    with (root / f"steps-{start}-{end}.jsonl").open("xb") as file:
        for record in records:
            file.write(wire(record) + b"\n")
    return dict(cost=sum(row["judge"]["cost"] for row in records),
                solved=sum(row["judge"]["solved"] for row in records),
                errors=sum(row["judge"]["error"] for row in records),
                process_digest=digest(records))


def _change(memory, spec, facts, root):
    view = Tariffs(memory)
    key = cache_key_i(spec)
    old = resolve_i(spec, view)
    prior = memory.record(key)
    def select(prices):
        gains = [3, 2] if old["rule"] else [1, 1]
        return max(range(2), key=lambda i: gains[i] / prices[i])
    ranks = [select(prices) for prices in ((1, 4), (4, 1))]
    require(ranks == [0, 1] and prior == memory.record(key), "price must not invalidate facts")
    independent = memory.record("sample:first")
    ban = memory.put("hold", {"reason": "instrument changed"}, kind="constraint")
    removed = memory.revoke(facts[1]["id"], "source changed")
    memory.restart()
    interim = resolve_i(spec, view)
    require(interim["rule"] is None and memory.get("derived:pair") is None
            and memory.get(key) is None and memory.record("sample:first") == independent
            and memory.valid("hold", ban), "not localized")
    request = dict(probe=facts[1]["x"], scope=spec["scope"], version=spec["version"], price=1)
    save(root / "recovery-request.json", request)
    x, y, z = request["probe"]
    replacement = dict(id="fee:fresh", session="new-meter", version=request["version"],
                       scope=request["scope"], x=request["probe"], y=x + max(y, z))
    save(root / "recovery-observed.json", replacement)
    revision = publish(memory, replacement)
    memory.release("hold", evidence_id=replacement["id"])
    memory.restart()
    current = resolve_i(spec, view)
    if memory.mode != "GUARD":
        require(current["rule"] == "110" and "fee:fresh" in current["support"]
                and "fee:1" not in current["support"], "recovery")
    if prior:
        require(not memory.valid(key, prior["revision"]) and "derived:pair" in removed, "stale proof")
    return dict(cost=request["price"], measurement=replacement, ranks=ranks, prices=[[1,4],[4,1]], removed=removed, prior=prior,
                blocked=interim, recovery=revision, restored=current, old_derivative=memory.get("derived:pair"),
                independent=independent)


def _target(memory, root, spec):
    from .transfer_examples import auction_rule, warehouse, warehouse_cases
    source = resolve_i(spec, Tariffs(memory))
    # Новые единицы — минуты ожидания, параллельная/последовательная комплектация.
    # Без местного свидетельства на двух неразличимых линиях выдача запрещена.
    candidate = source["rule"]
    x = [2, 5, 3]
    prediction = evaluate_i("tariff", candidate, x) if candidate else None
    local = []
    for gate, serial in [("pack-7", False), ("pack-3", True)]:
        proposal = dict(area=gate, version="site-4", values=x, predicted=prediction,
                        source=source["support"], request="signed-cycle")
        save(root / (gate + ".json"), proposal)
        minutes = sum(x) if serial else x[0] + max(x[1:])
        recorded = dict(id=gate, version="site-4", minutes=minutes)
        accepted = recorded["version"] == proposal["version"] and minutes <= 8
        rejected = candidate is not None and prediction != minutes
        memory.put("local:" + gate, recorded, metadata={"source": gate, "version": "site-4"})
        local.append(dict(proposal=proposal, observation=recorded, rejected=rejected,
                          action="approve" if accepted else "hold", cost=1))
    if candidate:
        require(not local[0]["rejected"] and local[1]["rejected"], "analogy not falsified")
    rows = [memory.get(k) for k in memory.keys("fact") if k.startswith("auction:")]
    rule = memory.get("auction-rule") if memory.mode == "FULL" else (auction_rule(rows) if rows else None)
    examples = [warehouse(case, rule) for case in warehouse_cases()]
    return dict(cost=2+sum(row["cost"] for row in examples), packing=local, warehouse=examples)


def stage(root, mode, action):
    spec, facts = _records()
    start = perf_counter_ns()
    with Memory(root / "ledger", mode, batch_size=1) as memory:
        load_ns = perf_counter_ns() - start
        before = memory.audit()
        if action in ("A", "B", "C"):
            record = facts["ABC".index(action)]
            revision = publish(memory, record)
            decision = resolve_i(spec, Tariffs(memory))
            result = dict(cost=1, observation=record, revision=revision, decision=decision)
        elif action == "II":
            result = _calibration(memory, root, spec, True)
        elif action in ("early", "resume", "continuous"):
            start, end = {"early": (0, 64), "resume": (64, 128), "continuous": (0, 128)}[action]
            result = _segment(memory, root, start, end)
            if end == 128:
                result["late"] = _calibration(memory, root, spec, False)
                result["cost"] += 1
        elif action == "IV":
            from .transfer_examples import auction_rule, auction_sessions
            result = _change(memory, spec, facts, root)
            lots = auction_sessions()
            keys = ["auction:" + str(i) for i in range(len(lots))]
            for k, lot in zip(keys, lots, strict=True):
                memory.put(k, lot, metadata={"source": k})
            if mode == "FULL":
                memory.put("auction-rule", auction_rule(lots), kind="rule", dependencies=keys)
            result.update(auction=lots, acquisition=len(lots))
            result["cost"] += len(lots)
        elif action == "V":
            result = _target(memory, root, spec)
        else:
            raise ValueError("unknown step")
        after = memory.audit()
        save(root / (action + ".json"), dict(mode=mode, action=action, load_ns=load_ns,
             before=before, after=after, result=result))


def _steps(root, name):
    return [json.loads(line) for line in (root / name).read_bytes().splitlines()]


def execute(work):
    import shutil
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=False)
    branches = {}
    def launch(root, branch, name):
        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v4.journey",
               str(root), branch, name]
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        if proc.returncode:
            raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-1400:])
        return read(root / (name + ".json"))
    for branch in ("GUARD", "INDEX", "FULL"):
        root = work / branch
        root.mkdir()
        actions = {}
        last = None
        for name in ("A", "B", "C", "II", "early", "resume", "IV", "V"):
            if name == "early":
                other = work / (branch + "-control")
                shutil.copytree(root, other)
                control = launch(other, branch, "continuous")
            receipt = launch(root, branch, name)
            if last:
                require(receipt["before"]["anchor"] == last["anchor"], "anchor changed while closed")
            actions[name] = receipt["result"]
            last = receipt["after"]
            if name == "early" and branch == "FULL":
                require(last["events"] > 100 and last["pages"] > 1, "short cursor audit")
            if name == "resume":
                steps = _steps(root, "steps-0-64.jsonl") + _steps(root, "steps-64-128.jsonl")
                require(_steps(other, "steps-0-128.jsonl") == steps
                        and last["digest"] == control["after"]["digest"], "restart divergence")
                reused = [i+1 for i, r in enumerate(steps) if r["proposal"]["basis"] and
                          any(steps[j]["input"]["task"]["scope"] == r["input"]["task"]["scope"]
                              for j in range(i - 32)) and
                          all(steps[j]["input"]["task"]["scope"] != r["input"]["task"]["scope"]
                              for j in range(max(0, i - 32), i))]
                actions[name].update(continuous_equal=True, beyond32=reused)
        branches[branch] = dict(actions=actions, cost=sum(r["cost"] for r in actions.values()),
                                reread_ns=sum(read(root / (n+".json"))["load_ns"] for n in actions))
    report = dict(phase="open", model=False, branches=branches,
                  first_divergence="A: GUARD records no positive facts; II: measured first choice")
    save(work / "journey.json", report)
    with (work / "journey.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["branch", "stage", "cost", "decision_and_basis"])
        for branch, row in branches.items():
            for name, result in row["actions"].items():
                writer.writerow([branch, name, result["cost"], wire(result).decode()])
    return report


if __name__ == "__main__":
    stage(Path(sys.argv[1]), *sys.argv[2:])
