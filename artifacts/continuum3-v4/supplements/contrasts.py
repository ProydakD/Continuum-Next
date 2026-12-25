"""Дополнительные парные проверки по событиям IV и V; не меняют зарегистрированный анализ."""
import gzip
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes())


def require(test, message):
    if not test:
        raise ValueError(message)


def iv(project):
    meta = load(project / "adaptation.json")
    s = meta["s"]
    seen = defaultdict(dict)
    with gzip.open(project / "adaptation.jsonl.gz") as stream:
        for line in stream:
            row = json.loads(line)
            branch, cell, step = row["branch"], row["cell"], row["step"]
            if not (s <= step < s + 64 and branch in {"WINDOW32", "ADAPT"}):
                continue
            e = row["event"]
            if e not in ("input", "proposal", "judge", "journal"):
                continue
            entry = seen[cell, step][branch] = seen[cell, step].get(branch, {})
            require(e not in entry, "duplicate IV event")
            entry[e] = row["value"]
            entry["input_hash"] = row["input_hash"]
    require(len(seen) == 8 * 64, "IV window coverage")
    counts, examples = Counter(), {}
    for (cell, step), pair in sorted(seen.items()):
        a, b = pair["ADAPT"], pair["WINDOW32"]
        require(a["input"] == b["input"] and a["input_hash"] == b["input_hash"], "IV input")
        if cell == "000" or a["input"]["area"]:
            continue
        key = {1: "win", -1: "loss", 0: "tie"}[a["judge"]["solved"] - b["judge"]["solved"]]
        counts[key] += 1
        if key == "tie" or key in examples:
            continue
        details = {}
        for branch, events in pair.items():
            proposal, judge = events["proposal"], events["judge"]
            details[branch] = dict(order=proposal["order"], votes=proposal["masses"],
                                   probes=judge["checks"], cost=judge["cost"], solved=judge["solved"],
                                   extra_stop=judge["extra_stop"], expected=judge["expected"])
        examples[key] = dict(cell=cell, step=step, task=a["input"]["id"], input=a["input"],
                             input_hash=a["input_hash"], branches=details)
    return dict(project=meta["project"], s=s, transitions=counts, examples=examples)


def v(directory):
    counts, example = Counter(), {}
    coverage = set()
    for path in sorted(directory.iterdir(), key=lambda p: int(p.name)):
        audit = load(path / "transfer-audit.json")
        project = audit["project"]
        require(project not in coverage, "V duplicate")
        coverage.add(project)
        counts["projects"] += 1
        choices = audit["contrast"]["alternatives"]
        require(len(choices) == len({row["rule"] for row in choices}) == 8 and
                len({row["port"] for row in choices}) == 5, "V local contrast")
        counts["targets_with_five_ports_for_eight_laws"] += 1
        commitments = load(path / "transfer-commitments.json")
        for arm in ("INDEX", "RULES"):
            require(commitments["FULL"] == commitments[arm], "V inputs or proposals diverged")
            counts["equal_commitments_" + arm] += len(commitments[arm])
        tasks = defaultdict(lambda: defaultdict(dict))
        with (path / "transfer.jsonl").open("rb") as stream:
            for line in stream:
                row = json.loads(line)
                branch = row["branch"]
                if branch not in ("FULL", "DONOR", "EMPTY", "INDEX", "RULES"):
                    continue
                require(row["project"] == project, "V project")
                one = tasks[row["task"]][branch]
                require(row["event"] not in one, "V duplicate in path")
                one[row["event"]] = row["payload"]
        require(len(tasks) == 5, "V missing task")
        for task, arms in tasks.items():
            require(len(arms) == 5 and all(len(v) == 7 for v in arms.values()), "missing event")
            base = arms["FULL"]
            variant = base["input"]["variant"]
            for name in ("DONOR", "EMPTY", "INDEX", "RULES"):
                require(variant == arms[name]["input"]["variant"], "different local input")
                counts["equal_local_inputs_" + name] += 1
            for name in ("INDEX", "RULES"):
                require(base == arms[name], "V difference in executed payload")
                counts["equal_seven_event_payloads_" + name] += 1
            kind = base["judge"]["kind"]
            if kind not in {"compatible", "exception", "other"}:
                continue
            ev = base["judge"]["verdict"]
            require(ev["solved"] and ev["grounded"], "V ungrounded")
            if kind == "exception":
                require(base["proposal"]["forecast"] != base["decision"]["local_bit"] and
                        base["decision"]["rejected"], "V exception missed")
                counts["exceptions_grounded_against_forecast"] += 1
            if path.name == "0":
                if not example:
                    example.update(project=project, contrast_hash=audit["contrast"]["target_sha256"],
                                   ports={r["rule"]: r["port"] for r in choices}, cases={})
                example["cases"][kind] = dict(task=task, local=variant,
                    full={k: base[k] for k in ("proposal", "observation", "decision")},
                    donor={k: arms["DONOR"][k] for k in ("proposal", "observation", "decision")})
    require(len(coverage) == 320, "V sample size")
    return dict(counts=counts, example=example)


if __name__ == "__main__":
    trials = Path(sys.argv[1]) / "trials"
    print(json.dumps({"IV_0": iv(trials / "IV/0"), "V": v(trials / "V")},
                     ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))
