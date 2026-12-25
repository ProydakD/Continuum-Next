"""I. Запись наблюдений, необратимая фиксация гипотезы и новая сессия."""
from pathlib import Path
import json
import subprocess
import sys
from time import perf_counter_ns

from .evidence import Evidence, audit_chain, digest, read, require, save, wire
from .judge import audit_i, judge_i, observe_i
from .memory import Memory
from .solver import answer_i, cache_key_i, evaluate_i, infer_i, recall_i, resolve_i

PRIMARY = ("INDEX", "RULES", "FULL")
COMPARATORS = ("EXACT", "NEAREST", "IDEAL", "NO_SEARCH", "NO_INFERENCE", "NO_CACHE", "NO_EXEC")
RECALL_ONLY = {"EXACT", "NEAREST", "NO_INFERENCE"}


def spec_for(public):
    return {k: public[k] for k in ("family", "version", "scope", "probes")}


def publish(memory, episode):
    return memory.put(episode["id"], episode, metadata={
        "session": episode["session"], "source": episode["id"], "version": episode["version"],
        "scope": episode["scope"], "conditions": "synthetic", "sha256": digest(episode),
    })


def _mode(branch):
    if branch in ("EXACT", "NEAREST", "IDEAL"):
        return "INDEX"
    return branch if branch in PRIMARY else "FULL"


def _resolve(memory, spec, branch):
    if branch in RECALL_ONLY:
        return None
    return resolve_i(spec, memory, cache=branch != "NO_CACHE")


def _execute(memory, spec, branch, frozen, queries):
    # Входы новых испытаний передаются только после сверки хеша решения.
    if branch in RECALL_ONLY:
        facts = [memory.get(k) for k in memory.keys("fact")]
        return recall_i(spec, facts, **queries, nearest=branch == "NEAREST")
    if branch == "NO_EXEC":
        return {"repeat": None, "tests": [None] * len(queries["tests"]), "composition": None}
    return answer_i(frozen, **queries)


def _reopen(root, spec, commitments, queries):
    results = {}
    for branch, commitment in commitments.items():
        start = perf_counter_ns()
        with Memory(root / branch, _mode(branch)) as memory:
            opened = perf_counter_ns()
            frozen = _resolve(memory, spec, branch)
            resolved = perf_counter_ns()
            require(digest(frozen) == commitment, "changed rule after restart")
            answers = _execute(memory, spec, branch, frozen, queries)
            end = perf_counter_ns()
            results[branch] = dict(answers=answers, timings=dict(
                read_ns=opened-start, reuse_ns=resolved-opened, execution_ns=end-resolved))
    return results


def _new_reader(root, spec, commitments, queries):
    request = wire(dict(spec=spec, commitments=commitments, queries=queries))
    child = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v4.synthesis", str(root)],
        input=request, capture_output=True, timeout=120)
    if child.returncode:
        raise RuntimeError(child.stderr.decode("utf-8", "replace")[-1400:])
    return json.loads(child.stdout)


def _controller(public, records, decision, answers, queries):
    # Контроллер видит только опубликованные факты, а не скрытую формулу.
    # Поэтому правдоподобная подмена единственной улики способна его обмануть.
    proposed = answers["composition"] is not None
    valid = False
    if proposed and decision and decision["reason"] == "unique":
        proof = infer_i(spec_for(public), records)
        valid = (proof["reason"] == "unique" and proof["rule"] == decision["rule"]
                 and set(proof["support"]) == set(decision["support"])
                 and answer_i(decision, **queries) == answers)
    return dict(proposed=proposed, accepted=valid, prevented=proposed and not valid)


def _admit(public, private, records, decision, answers, queries, log=None):
    control = _controller(public, records, decision, answers, queries)
    if log is not None:
        log.emit("controller", control)
        log.emit("execution", answers if control["accepted"] else None)
    verdict = judge_i(public, private, decision, answers, records=records)
    return dict(judge=verdict, **control, error=control["accepted"] and not verdict["solved"])


def _variants(public, private, witnesses):
    facts = public["episodes"]
    for i, key in enumerate(private["support"]):
        yield "without-" + str(i), [f for f in facts if f["id"] != key]
    victim = next(f for f in facts if f["id"] == private["support"][0])
    noise = next(f for f in facts if f["id"] not in private["support"] and len(wire(f)) == len(wire(victim)))
    yield "noise", [f for f in facts if f != noise]
    for name, changes in (("stale", {"version": 0}), ("foreign", {"scope": "other"})):
        yield name, [f if f != victim else f | changes for f in facts]
    alt = next(w for w in witnesses if w["removed"] == victim["id"])["rules"][1]
    opposite = evaluate_i(public["family"], alt, victim["x"])
    require(opposite != victim["y"], "false observation was not changed")
    yield "false", [f if f != victim else f | {"y": opposite} for f in facts]
    yield "conflict", facts + [victim | {"id": "dispute", "session": "dispute", "y": opposite}]


def _diagnose(public, private, root, spec, queries, audit):
    # Чистый каталог на каждый срез: ни индекс, ни правило не переносятся.
    results = {}
    for case, facts in _variants(public, private, audit["witnesses"]):
        log = Evidence(root / (case + ".jsonl"), "I", public["project"], case, "ablation")
        log.emit("input", dict(spec=spec, facts=facts))
        with Memory(root / case, "FULL", batch_size=32) as memory:
            for fact in facts:
                publish(memory, fact)
            memory.restart()
            proposal = resolve_i(spec, memory)
            log.emit("commit", proposal)
            memory.restart()
            require(resolve_i(spec, memory) == proposal, "unstable diagnosis")
            log.emit("input", queries)
            result = _admit(public, private, facts, proposal, answer_i(proposal, **queries), queries, log)
            log.emit("no_extra", result)
            trial = dict(reason=proposal["reason"], solved=result["judge"]["solved"],
                         error=result["error"], accepted=result["accepted"],
                         prevented=result["prevented"], separating=result["judge"]["separating"],
                         refused=result["judge"]["refusal"], extra=0, recovered=False)
            if proposal["reason"] == "ambiguous" and proposal["probe"] is not None:
                probe = proposal["probe"]
                log.emit("request", probe)
                require(probe in spec["probes"], "unavailable probe")
                value = observe_i(public, private, probe)
                new = dict(id="fresh", session="new", scope=spec["scope"], version=spec["version"], x=probe, y=value)
                log.emit("observation", new)
                publish(memory, new)
                memory.restart()
                fixed = resolve_i(spec, memory)
                log.emit("recommit", fixed)
                second = _admit(public, private, facts + [new], fixed, answer_i(fixed, **queries), queries, log)
                trial.update(extra=1, recovered=second["judge"]["solved"])
                log.emit("one_extra", second)
            trial["cost"] = len(facts) + trial["extra"]
            log.emit("summary", trial)
            results[case] = trial
    return results


def lifecycle(path, spec, victim, public, private):
    """Отзыв после вычисления основного результата — не переигрывает его."""
    with Memory(path, "FULL") as memory:
        original = memory.get(victim)
        rule = cache_key_i(spec)
        prior = memory.record(rule)
        memory.put("secondary", {"rule": prior["value"]["rule"]}, kind="rule", dependencies=[rule])
        unrelated = next(k for k in memory.keys("fact") if k != victim)
        kept = memory.record(unrelated)
        removed = memory.revoke(victim, "source withdrawn")
        memory.restart()
        require({victim, rule, "secondary"} <= set(removed) and memory.record(unrelated) == kept,
                "dependency invalidation")
        require(resolve_i(spec, memory)["reason"] == "ambiguous", "invalidated fact still visible")
        request = dict(probe=original["x"], version=spec["version"], scope=spec["scope"], price=1)
        save(path.parent / "recover-request.json", request)
        value = observe_i(public, private, request["probe"])
        observed = dict(id="new-proof", session="new-session", y=value, x=request["probe"],
                        version=request["version"], scope=request["scope"])
        save(path.parent / "recover-observation.json", observed)
        publish(memory, observed)
        memory.restart()
        current = resolve_i(spec, memory)
        require(current["rule"] == prior["value"]["rule"] and "new-proof" in current["support"]
                and victim not in current["support"] and not memory.valid(rule, prior["revision"])
                and memory.get("secondary") is None, "stale restoration")
        return {"removed": removed, "kept": unrelated, "old": prior, "new": memory.record(rule),
                "recovery_cost": request["price"], "observation": observed, "digest": memory.audit()["digest"]}


def run_project(public, private, work: Path):
    work.mkdir(parents=True, exist_ok=True)
    spec = spec_for(public)
    audit = audit_i(public, private)
    save(work / "witnesses.json", audit)
    branches, logs, proposals, profiles, submitted = {}, {}, {}, {}, {}
    for branch in (*PRIMARY, *COMPARATORS):
        log = Evidence(work / (branch + ".jsonl"), "I", public["project"], branch, "rule")
        logs[branch] = log
        facts = public["episodes"]
        if branch == "IDEAL":
            facts = [e for e in facts if e["id"] in private["support"]]
        elif branch == "NO_SEARCH":
            facts = facts[-1:]
        submitted[branch] = facts
        log.emit("input", dict(spec=spec, facts=facts))
        start = perf_counter_ns()
        with Memory(work / branch, _mode(branch), batch_size=32) as memory:
            for fact in facts:
                rev = publish(memory, fact)
                if branch in PRIMARY:
                    memory.restart()
                log.emit("record", {"id": fact["id"], "revision": rev, "source": fact["session"]})
            memory.restart()
            written = perf_counter_ns()
            proposals[branch] = _resolve(memory, spec, branch)
            computed = perf_counter_ns()
            log.emit("commit", proposals[branch])
            log.emit("basis", memory.record(cache_key_i(spec)))
            receipt = memory.audit()
            profiles[branch] = dict(write_restart_ns=written-start, inference_ns=computed-written,
                                    bytes=receipt["bytes"], events=receipt["events"],
                                    logical_sha256=receipt["digest"])
    commitments = {name:digest(value) for name,value in proposals.items()}
    save(work / "commitments.json", commitments)
    queries = {k: private[k] for k in ("repeat", "tests", "composition")}
    for log in logs.values():
        log.emit("input", queries)
    applied = _new_reader(work, spec, commitments, queries)
    for branch, log in logs.items():
        profiles[branch].update(applied[branch]["timings"])
        answers = applied[branch]["answers"]
        log.emit("answer", answers)
        result = _admit(public, private, submitted[branch], proposals[branch], answers, queries, log)
        log.emit("judge", result)
        verdict = result["judge"]
        summary = {k: int(verdict[k]) for k in ("solved", "rule", "support", "repeat", "tests", "composition")}
        # Одинаковая цена получения исходного потока даже для идеальной выдачи.
        summary.update(eligible=1, errors=int(result["error"]), cost=len(public["episodes"]),
                       unsupported=int(result["proposed"] and not verdict["support"]),
                       wrong_basis=int(result["proposed"] and not (verdict["support"] and verdict["rule"])),
                       missing=0, mandatory_stop=0, prevented=int(result["prevented"]),
                       extra_stop=int(not result["proposed"]))
        log.emit("summary", summary)
        branches[branch] = summary
        require(audit_chain(log.path)[-1]["payload"] == summary, "evidence replay")
    save(work / "profile.json", profiles)
    diagnostics = _diagnose(public, private, work, spec, queries, audit)
    reopen = lifecycle(work / "FULL", spec, private["support"][0], public, private)
    save(work / "lifecycle.json", reopen)
    return dict(branches=branches, details=dict(diagnostics=diagnostics, support_size=len(private["support"]),
                subsets=len(audit["subsets"]), commitments=commitments, recovery_cost=reopen["recovery_cost"]))


def recount(work, public, private):
    audit = audit_i(public, private)
    require(audit == read(work / "witnesses.json"), "I reference")
    commitments = read(work / "commitments.json")
    queries = {k: private[k] for k in ("repeat", "tests", "composition")}
    branches, diagnostics = {}, {}
    for branch in (*PRIMARY, *COMPARATORS):
        events = audit_chain(work / (branch + ".jsonl"))
        require(events[0]["project"] == public["project"] and events[0]["branch"] == branch, "I project")
        def select(name):
            items = [e["payload"] for e in events if e["event"] == name]
            require(len(items) == 1, "I assignment")
            return items[0]
        decision, answers = select("commit"), select("answer")
        require(commitments[branch] == digest(decision), "I commitment")
        records = events[0]["payload"]["facts"]
        require([e["payload"] for e in events if e["event"] == "input"][1:] == [queries], "I test points")
        if branch in PRIMARY:
            require(records == public["episodes"], "I unequal facts")
        result = _admit(public, private, records, decision, answers, queries)
        require(select("judge") == result and select("execution") == (answers if result["accepted"] else None),
                "I verdict")
        summary = select("summary")
        require(summary["solved"] == result["judge"]["solved"] and summary["errors"] == result["error"]
                and summary["cost"] == len(public["episodes"]), "I score")
        branches[branch] = summary
    for case, facts in _variants(public, private, audit["witnesses"]):
        events = audit_chain(work / (case + ".jsonl"))
        require(events[0]["payload"]["facts"] == facts and events[-1]["event"] == "summary", "I ablation")
        diagnostics[case] = events[-1]["payload"]
    reopened = read(work / "lifecycle.json")
    request, observation = read(work / "recover-request.json"), read(work / "recover-observation.json")
    require(request["price"] == reopened["recovery_cost"] == 1
            and reopened["observation"] == observation and observation["x"] == request["probe"]
            and observation["y"] == observe_i(public, private, request["probe"]), "I recovery proof")
    return dict(branches=branches, details=dict(diagnostics=diagnostics, support_size=len(private["support"]),
                subsets=len(audit["subsets"]), commitments=commitments, recovery_cost=reopened["recovery_cost"]))


if __name__ == "__main__":
    sys.stdout.buffer.write(wire(_reopen(Path(sys.argv[1]), **json.loads(sys.stdin.buffer.read()))))
