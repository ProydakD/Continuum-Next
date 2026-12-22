"""Мир, а не число чтений, — единица анализа."""
from math import comb, log, sqrt
from statistics import median


def paired(first, second):
    n = len(first)
    wins = losses = 0
    for a, b in zip(first, second, strict=True):
        wins += int(a and not b)
        losses += int(b and not a)
    m = wins + losses
    delta = (wins - losses) / n
    # Для парных различий в [-1,1]. Консервативно и при нуле несовпадающих пар.
    half = sqrt(2 * log(40) / n)
    return dict(n=n, first=sum(first), second=sum(second), wins=wins, losses=losses,
                ties=n - m, delta=delta, hoeffding95=[max(-1, delta - half), min(1, delta + half)],
                sign_p=min(1., 2 * sum(comb(m, i) for i in range(min(wins, losses) + 1)) / 2**m))


def panel(rows):
    readings = [r["readings"] for r in rows]

    def values(k, metric="goal_ok"):
        return [r[k]["score"][metric] for r in readings]

    def contrast(metric):
        return paired(values("C", metric), values("E", metric))

    names = readings[0].keys()
    return dict(
        paired_id=contrast("action_ok"), paired_grounded=contrast("goal_ok"),
        goals={k: sum(values(k)) for k in names},
        protocol={k: sum(values(k, "protocol_ok")) for k in names},
        binding_errors={k: len(rows) - sum(values(k, "bindings_ok")) for k in names},
        basis_errors={k: len(rows) - sum(values(k, "basis_ok")) for k in names},
        refusals={k: sum(r[k]["response"]["answer"].get("action") == "RECHECK" for r in readings) for k in names},
        incorrect_refusals={k: sum(values(k, "unjustified_refusal")) for k in names},
        reader_errors={k: sum(values(k, "reader_error")) for k in names},
        inferences={k: sum(r[k]["response"]["inferences"] for r in readings) for k in names},
        bytes={k: sum(r[k]["bytes"] for r in readings) for k in names},
        limited={b: {k: sum(r["limited"][b][k]["score"]["goal_ok"] for r in rows)
                     for k in "ABCDE"} for b in ("1", "0")},
        memo_bytes=sum(r["memo"]["bytes"] for r in rows), memo_ns=sum(r["memo"]["ns"] for r in rows),
        parse_ns=sum(r["D"]["parse_ns"] for r in readings),
        stale=sum(values("changed", "stale_use")),
        recovery_stale=sum(values("recovery", "stale_use")))


def summarize(results):
    """Отдельно цена пользовательского пути и всех производных контрольных чтений."""
    fixed = panel([r["fixed"] for r in results])
    own = panel([r["own"] for r in results])
    traces = [r["trajectory"] for r in results]
    attempts = [a for trace in traces for a in trace["episodes"]]
    all_attempts = attempts + [t["recovery"] for t in traces]
    author = [a[k] for a in all_attempts for k in ("choose", "publish") if k in a]
    reads = [r["own"]["readings"] for r in results]
    reader = [r[k]["response"] for r in reads for k in ("C", "changed", "recovery")]
    change_ok, retained, next_ok = [], [], []
    for row, trace in zip(reads, traces, strict=True):
        answer = row["changed"]["response"]["answer"]
        outcome = row["changed"]["score"]
        correct_source = answer.get("next_source") == trace["change"]["source"]
        next_ok.append(correct_source)
        kept = (len(trace["changed"]["rules"]) == 1 and outcome["bindings_ok"] and outcome["basis_ok"]
                and not outcome["stale_use"])
        retained.append(kept)
        change_ok.append(correct_source and kept and outcome["protocol_ok"])
    path = dict(measurements=sum(len(a["rows"]) for a in all_attempts),
                redundant=sum(not a["status"]["distinguishing"] for a in all_attempts),
                skipped=sum(len(a["skipped"]) for a in all_attempts),
                checks=sum(r["inferences"] for r in reader), calls=len(author) + len(reader),
                peak=max(r["allocated_bytes"] for r in author + reader),
                cycle_ms=median(t["cycle_ns"] + sum(r[k]["response"]["ns"] for k in ("C", "changed", "recovery"))
                                for t, r in zip(traces, reads, strict=True)) / 1e6,
                **{k: sum(r[k] for r in author + reader)
                   for k in ("lines", "inferences", "evaluations", "input_bytes", "output_bytes", "ns")})
    return dict(n=len(results), fixed=fixed, own=own, path=path, retained=sum(retained),
                changed=sum(change_ok), next_source=sum(next_ok),
                pairs=sum(len(t["snapshots"][-1]["rules"]) == 2 for t in traces),
                identified=sum(a["status"]["distinguishing"] for a in attempts),
                pre_refuted=sum(a.get("refuted", False) for a in attempts),
                verified=sum(a["outcome"] == "verified" for a in attempts),
                computed=sum(a.get("recomputed", {}).get("accepted", False) for a in attempts),
                bad_operations=sum(a["outcome"] in ("invalid_plan", "invalid_publication") for a in all_attempts),
                wall_seconds=sum(r["wall_ns"] for r in results) / 1e9)
