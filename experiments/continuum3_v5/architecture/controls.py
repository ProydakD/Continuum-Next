"""Открытые разложения. Ни один контроль не участвует в первичном сравнении."""

from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .reference import Replay, canonical, digest, exercise, expected
from .run import AUDIT, CLOCK, CONTEXT, ENGINES, REOPEN, durability, measure, put, segment, withdraw, write_json


def storage():
    events = [put(i, f"v{i}", [f"v{i-1}"] if i else []) for i in range(32)]
    events.append(withdraw(32, "o8"))
    flow = [*events, REOPEN, dict(op="changes", limit=100), AUDIT]
    required = expected(flow)
    results = {name: measure(name, flow, required) for name in ENGINES}
    if any(x["failure"] for x in results.values()):
        raise ValueError("storage control mismatch")
    return dict(flow=flow, branches=results)


class Snapshot:
    """Замороженные факты одного контекста: не изменяемая память и не участник V."""

    def __init__(self, events, mode):
        self.parents = {}
        self.children = defaultdict(set)
        self.basis = defaultdict(list)
        self.cache = {} if mode == "rules" else None
        self.reverse = mode in ("reverse", "rules")
        gone = {e["target"] for e in events if e["op"] == "withdraw"}
        for rev, event in enumerate(events, 1):
            if event["op"] != "put":
                continue
            key, parents = event["key"], event["requires"]
            self.parents[key] = parents
            if event["id"] not in gone:
                self.basis[key].append(dict(id=event["id"], rev=rev))
            if self.reverse:
                for parent in parents:
                    self.children[parent].add(key)

    def downstream(self, root):
        todo, found = [root], set()
        while todo:
            target = todo.pop()
            children = self.children[target] if self.reverse else [
                key for key, parents in self.parents.items() if target in parents]
            for key in children:
                if key not in found:
                    todo.append(key)
                    found.add(key)
        return sorted(found)

    def select(self, key):
        if self.cache is not None and key in self.cache:
            return self.cache[key]
        todo, seen = [key], set()
        while todo:
            target = todo.pop()
            if target not in seen:
                seen.add(target)
                todo.extend(self.parents[target])
        reason = None
        if not self.basis[key]:
            reason = "withdrawn"
        elif not all(self.basis[k] for k in seen):
            reason = "prerequisite"
        basis = [] if reason else sorted((r for k in seen for r in self.basis[k]), key=lambda r: r["rev"])
        result = dict(key=key, action="recheck" if reason else "use", reason=reason, basis=basis)
        if self.cache is not None:
            self.cache[key] = result
        return result


def indices():
    events = [put(i, f"k{i}", [f"k{(i-1)//2}"] if i else []) for i in range(160)]
    events += [put(160, "k0"), withdraw(161, "o0"), withdraw(162, "o2")]
    queries = [
        dict(op="select", **CONTEXT, keys=[f"k{i}", "k0", "k2"]) for i in range(160)]
    queries.extend(dict(op="impact", scope="shop", key=f"k{i}") for i in range(12))
    queries *= 3
    replay = Replay()
    for event in events:
        replay.apply(event)
    start = CLOCK()
    truth = [replay.query(q) for q in queries]
    results = {"replay": dict(read_ns=CLOCK() - start, sha256=digest(truth))}
    for mode in ("facts", "reverse", "rules"):
        start = CLOCK()
        snapshot = Snapshot(events, mode)
        built = CLOCK()
        replies = []
        for q in queries:
            result = (dict(keys=snapshot.downstream(q["key"])) if q["op"] == "impact"
                      else dict(rows=[snapshot.select(k) for k in q["keys"]]))
            replies.append(dict(rev=len(events), **result))
        end = CLOCK()
        if canonical(replies) != canonical(truth):
            raise ValueError(f"{mode}: first divergent snapshot")
        results[mode] = dict(build_ns=built - start, read_ns=end - built, sha256=digest(replies))
    return dict(events=events, queries=queries, results=results)


def plan(packet, policy):
    donor = next(r["event"] for r in packet["rows"] if r["event"]["key"] == packet["target"])
    failed = any(r["event"]["payload"].get("miss") for r in packet["rows"])
    if policy == "zero" or (policy == "pause" and failed):
        return 0
    return donor["payload"]["channel"]


def trajectory(branch, policy, channels):
    # Скрытые каналы доступны контроллеру, но не функции plan.
    sessions = []
    trace = []
    replay = Replay()
    verifier_ns = 0
    with TemporaryDirectory(dir=".") as scratch:
        path = Path(scratch) / "flow.db"

        def run(commands):
            nonlocal verifier_ns
            metrics, replies = segment(branch, path, commands)
            start = CLOCK()
            required = [exercise(replay, command) for command in commands]
            if canonical(required) != canonical(replies):
                raise ValueError("trajectory proof mismatch")
            verifier_ns += CLOCK() - start
            sessions.append(metrics)
            return replies

        started = CLOCK()
        run([put(i, f"source{i}", payload={"channel": 1}) for i in range(4)])
        for i in range(4):
            packet = run([dict(op="facts", **CONTEXT)])[0]
            packet["target"] = f"source{i}"
            first = plan(packet, policy)
            probes = [first]
            if first != channels[i]:
                probes.append(1 - first)
            if probes[-1] != channels[i]:
                raise ValueError("no fresh measurement")
            paid = put(i + 4, f"local{i}", payload=dict(channel=probes[-1], miss=len(probes) == 2))
            receipt, proof = run([paid, dict(op="select", **CONTEXT, keys=[paid["key"]])])
            basis = proof["rows"][0]["basis"]
            if receipt["repeated"] or basis != [dict(id=paid["id"], rev=receipt["rev"])]:
                raise ValueError("unproven decision")
            trace.append(dict(packet_sha256=digest(packet), first=first, probes=probes,
                              decision=probes[-1], basis=basis))
        run([AUDIT])
        wall_ns = CLOCK() - started
    return dict(trace=trace, solved=len(trace), cost=sum(len(t["probes"]) for t in trace),
                wall_ns=wall_ns, verifier_ns=verifier_ns, process_count=len(sessions))


def solver():
    experiments = {}
    for channels, target_costs in (([0, 1, 1, 1], [5, 7, 8]), ([0, 0, 0, 0], [8, 4, 5])):
        for policy, cost in zip(("always", "zero", "pause"), target_costs):
            results = {name: trajectory(name, policy, channels) for name in ENGINES}
            if (results["SQL"]["trace"] != results["FULL"]["trace"]
                    or any(v["cost"] != cost for v in results.values())):
                raise ValueError("solver control mismatch")
            experiments[str(channels) + ":" + policy] = results
        for branch in ENGINES:
            hashes = {v[branch]["trace"][0]["packet_sha256"] for v in experiments.values()}
            if len(hashes) != 1:
                raise ValueError("different initial packet")
    return experiments


def controls(output):
    durability(output)
    for check in (storage, indices, solver):
        result = check()
        write_json(output / (check.__name__ + ".json"), result)
        print(f"{check.__name__} verified", flush=True)
