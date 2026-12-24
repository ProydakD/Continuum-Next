"""Дополнение после раскрытия P3. Пересобирает синтетические входы в памяти.
Не импортирует планировщик, исполнителя сессии, функцию судьи или закрытые журналы.
Печатает агрегаты, а не значения каналов или ключи ответов.
"""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import gzip
import json
from statistics import median
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1]))
from experiments.cn_trials.cases import generate


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def rows(folder, name):
    with gzip.open(folder / f"{name}.jsonl.gz") as stream:
        for line in stream:
            yield json.loads(line)


def outcome(family, reading):
    values, actual, timeout = reading
    if timeout:
        return "timeout"
    if family == "timeline":
        expected = median(values)
    elif family == "routing":
        expected = (values[0] << 8) | values[1]
    elif family == "settlement":
        expected = sum(n * scale for n, scale in zip(values, [100, 1], strict=True))
    else:
        assert family == "gauge"
        expected = values[0] * values[0]
    return "hit" if actual != expected else "miss"


def first_choices(task, tasks):
    """Два расчёта на общей истории, различается только учёт таймаутов."""
    events = task["shared"] + task["external"]
    withdrawn = {r[-1] for r in events if r[2] == "withdrawn"}
    votes = {m: {} for m in task["order"]}
    disagree = False
    for step, method, result, _, source in events:
        old = tasks[f"{task['project']}.{step}"]
        if source in withdrawn or any(task[k] != old[k] for k in ("version", "conditions", "scope")):
            continue
        current = votes[method]
        if {current.get(source), result} == {"hit", "miss"}:
            disagree = True
        current[source] = result

    def choose(exclude_errors):
        def rank(method):
            reports = [v for v in votes[method].values() if v != "timeout" or not exclude_errors]
            rate = Fraction(reports.count("hit") + 1, len(reports) + 2)
            return -rate, task["prices"][method], task["delays"][method]
        return min(task["order"], key=rank)

    return choose(False), choose(True), disagree


def source_review(folder):
    plan = json.loads((folder / "plan.json").read_bytes())
    registered = json.loads((folder / "manifest.json").read_bytes())
    assert sha256(encode(plan)).hexdigest() == registered["plan_hash"]
    inputs, specimens = sha256(), sha256()
    tasks, signals, eligibility, shared, measured = {}, {}, {}, set(), set()
    counts, truth, groups = Counter(), Counter(), defaultdict(Counter)
    for i, project in enumerate(plan["projects"]):
        family = plan["families"][i % len(plan["families"])]
        public, private = generate(plan["series"], project, family, plan["steps"], plan["seed"])
        for task, specimen in zip(public, private, strict=True):
            inputs.update(encode(task) + b"\n")
            specimens.update(encode(specimen) + b"\n")
            key = task["task"]
            assert key not in tasks and task["project"] == specimen["project"] == project
            assert task["step"] == specimen["step"]
            tasks[key] = task
            signals[key] = {m: outcome(family, c) for m, c in specimen["channels"].items()}
            assert [m for m, v in signals[key].items() if v == "hit"] == [specimen["fault"]]
            eligibility[key] = task["authorized"] and specimen["delivery_epoch"] == task["epoch"]
            for number, method, result, issuer, source in task["shared"] + task["external"]:
                assert 0 < number < task["step"]
                prev = f"{project}.{number}"
                if issuer == "shared":
                    assert source == prev + "." + method and result == signals[prev][method]
                    shared.add((prev, method))
                elif source != prev + "." + method:
                    assert issuer == "witness" and source == f"{project}.{number - 1}.{method}"
                    assert {result, signals[f"{project}.{number - 1}"][method]} == {"hit", "miss"}
                    counts["designed_conflict"] += 1
                elif result == "withdrawn":
                    counts["withdrawals"] += 1
                else:
                    assert issuer == "witness" and result == signals[prev][method]
                    counts["clean_witnesses"] += 1
    assert inputs.hexdigest() == registered["inputs_hash"]
    assert specimens.hexdigest() == registered["specimens_hash"]
    for row in rows(folder, "inputs"):
        assert row == tasks[row["task"]]
        counts["tasks"] += 1
    assert counts["tasks"] == len(tasks)
    comparisons, shared_choices = {}, {}
    seen = set()
    for entry, result, judge in zip(rows(folder, "assignments"), rows(folder, "trials"),
                                    rows(folder, "judge"), strict=True):
        identity, key = entry["id"], entry["task"]
        assert identity == result["id"] == judge["id"] and identity not in seen
        seen.add(identity)
        assert entry["solvable"] == eligibility[key] != entry["must_refuse"]
        assert entry["input_hash"] == result["input_hash"] == sha256(encode(tasks[key])).hexdigest()
        assert judge["trial_hash"] == sha256(encode(result)).hexdigest()
        observed = False
        for c in result["calls"]:
            method = c["actual"]
            if method is None:
                assert c["result"] is None
                continue
            assert tasks[key]["authorized"] and not observed
            assert c["result"] == signals[key][method]
            measured.add((key, method))
            truth[c["result"]] += 1
            observed = c["result"] == "hit"
        assert observed == judge["test_ok"]
        if result["submitted"]:
            assert observed and eligibility[key]
            assert result["delivery"] == {"input_hash": entry["input_hash"], "task": key,
                                          "method": result["proposal"]}
            assert signals[key][result["proposal"]] == "hit"
        assert judge["solved"] == (eligibility[key] and result["submitted"] and observed)
        assert judge["refusal_ok"] == (not eligibility[key] and not result["submitted"])
        if entry["history"] == "shared" and eligibility[key] and entry["strategy"] in ("B2", "N1"):
            first = result["calls"][0]
            shared_choices.setdefault(key, {})[entry["strategy"]] = first["actual"]
        if entry["history"] == "own" and eligibility[key] and entry["strategy"] in ("N1", "S0", "B2", "RESET"):
            by_arm = comparisons.setdefault(key, {})
            by_arm[entry["strategy"]] = (int(judge["solved"]), result["conflict_history"],
                                         bool(result["failed_history"]))
    for key, by_arm in comparisons.items():
        solved, conflict, failed = by_arm["N1"]
        tags = [tasks[key]["family"], "steps_01_40" if tasks[key]["step"] <= 40 else "steps_41_100",
                "conflict" if conflict else "no_conflict", "prior_failure" if failed else "no_prior_failure"]
        for tag in tags:
            for ref in ("S0", "B2", "RESET"):
                groups[tag][ref] += by_arm[ref][0]
            groups[tag]["solvable"] += 1
            groups[tag]["N1"] += solved
    counts.update(assignments=len(seen), shared=len(shared), shared_measured=len(shared & measured),
                  shared_not_selected=sum(tasks[k]["authorized"] for k, _ in shared - measured),
                  shared_no_authority=sum(not tasks[k]["authorized"] for k, _ in shared - measured))
    rank = Counter()
    for key, by_arm in shared_choices.items():
        note, filtered, conflict = first_choices(tasks[key], tasks)
        assert note == by_arm["B2"]
        assert by_arm["N1"] == (None if conflict else filtered), (key, by_arm, filtered, conflict)
        rank["compared"] += 1
        if conflict:
            rank["conflict_abstentions"] += 1
        elif note != filtered:
            rank["timeout_changes"] += 1
            for label, method in by_arm.items():
                rank[label + "_first_hits_when_changed"] += signals[key][method] == "hit"
        else:
            rank["matched"] += 1
    return dict(plan_sha=registered["plan_hash"], inputs_match=True, specimens_match=True,
                counts=counts, probes=truth, own_solvable_by_N1_prefix=groups, shared_first_rank=rank)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    print(json.dumps({"development": source_review(ROOT / "development" / "trials"),
                      "holdout": source_review(ROOT / "trials")},
                     sort_keys=True, indent=2))
