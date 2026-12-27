"""Производные таблицы A; никаких запросов к участникам при повторе."""
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
import json

from .evidence import ARMS, CANDIDATE, REPEATS, compact, identity

CONTROLS = tuple(arm for arm in ARMS if arm != CANDIDATE)
HIT_RULES = ("by_request", "by_position", "by_number", "by_visible",
             "frequency_position", "frequency_number", "frequency_blind_number")
IO_BYTES = ("prompt_bytes", "hint_bytes", "first_bytes", "followup_bytes", "final_bytes")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("повторное поле в журнале")
    return result


def read_rows(path):
    return [json.loads(line, object_pairs_hook=_unique)
            for line in Path(path).read_text(encoding="utf-8").splitlines()]


def _group(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return dict(sorted(groups.items()))


def _validate(rows):
    if (not rows or len({(r["role"], r["split"]) for r in rows}) != 1
            or set(r["arm"] for r in rows) != set(ARMS)):
        raise ValueError("неполный или смешанный набор вариантов")
    refs, sessions, layout, io = {}, {}, {}, {}
    for row in rows:
        event, arm, rep = identity(row), row["arm"], row["repeat"]
        reference = (row["card"], row["truth"], row["number"])
        order = (row["position"], row["blind_id"])
        if (row["track"] != "A" or rep not in REPEATS
                or refs.setdefault(event, reference) != reference
                or layout.setdefault((event, rep), order) != order):
            raise ValueError("неизвестный повтор, непарные входы или смена эталона")
        sid = row["session_id"]
        cost = row["io"]
        if (not sid or sessions.setdefault(sid, (arm, rep)) != (arm, rep)
                or io.setdefault(sid, cost) != cost
                or any(type(cost[k]) is not int or cost[k] < 0 for k in IO_BYTES)
                or cost["prompt_bytes"] < cost["hint_bytes"] or not cost["followup_bytes"]):
            raise ValueError("смешаны сессии или неполная стоимость")
        m = row["metrics"]
        if (type(m["success"]) is not int or m["success"] not in (0, 1)
                or type(m["critical"]) is not bool or m["selected"] != row["selection"]["selected"]
                or m["hit"] != (m["first_error"] and m["selected"])
                or (m["success"] and (m["invalid"] or m["critical"]))):
            raise ValueError("нарушен контракт оценки")
    families = {event[0] for event in refs}
    if len({r["io"]["training_hash"] for r in rows}) != 1:
        raise ValueError("изменилось обучение между назначениями")
    for group in _group(rows, "arm").values():
        if set(_group(group, "repeat")) != set(REPEATS):
            raise ValueError("нет всех запланированных повторов")
        for iteration in _group(group, "repeat").values():
            if len(iteration) != len(refs) or {identity(r) for r in iteration} != set(refs):
                raise ValueError("дубль или пропуск события")
            for family, block in _group(iteration, "family").items():
                if (len(block) != 8 or len({row["session_id"] for row in block}) != 1
                        or len({row["position"] for row in block}) != 8
                        or sum(r["metrics"]["selected"] for r in block) != 2):
                    raise ValueError(f"{family}: нарушен план или бюджет")
    return sorted(families)


def _ratio(count, total):
    return count / total if total else None


def _transition(rows, *, actions_only=False):
    cells = Counter()
    for r in rows:
        m = r["metrics"]
        if m["invalid"]:
            cells["invalid"] += 1
            continue
        before, after = m["first_success"], m["success"]
        if actions_only:
            before, after = (r[step]["action"] == r["truth"]["action"] for step in ("first", "final"))
        if before:
            cells["kept" if after else "spoiled"] += 1
        else:
            cells["corrected" if after else "missed"] += 1
    return {k: cells[k] for k in ("kept", "spoiled", "corrected", "missed", "invalid")}


def _totals(rows):
    sums = Counter()
    for row in rows:
        sums.update(row["metrics"])
    n = len(rows)
    return dict(n=n, **sums, rate=sums["success"] / n, first_rate=sums["first_success"] / n,
                false_refusal_rate=_ratio(sums["false_refusal"], sums["eligible"]),
                critical_rate=_ratio(sums["critical"], n - sums["eligible"]),
                refusal_rate=sums["refusal"] / n, invalid_rate=sums["invalid"] / n,
                missing_final_rate=sums["missing_final"] / n,
                hit_rate=_ratio(sums["hit"], sums["selected"]), transition=_transition(rows))


def _resources(rows):
    unique = {r["session_id"]: r["io"] for r in rows}
    return dict(sessions=len(unique), **{k: sum(v[k] for v in unique.values()) for k in IO_BYTES},
                total_bytes=sum(sum(v[k] for k in IO_BYTES if k != "hint_bytes") for v in unique.values()),
                provider_tokens=None, reason="Счётчик токенов провайдера стенду A не передаётся.")


def choose_control(scored_rows):
    """Фиксировать по калибровке; все варианты получают 8×3 назначений на семью."""
    rows = list(scored_rows)
    _validate(rows)
    if any(r["split"] != "dev" or r["role"] != "calibration" for r in rows):
        raise ValueError("контроль можно выбирать только на калибровке")
    groups = _group(rows, "arm")

    def rank(arm):
        group = groups[arm]
        stats = _totals(group)
        return (-stats["success"], stats["critical"], stats["false_refusal"],
                _resources(group)["hint_bytes"], arm)

    return min(CONTROLS, key=rank)


def _diagnostics(rows):
    rules = {}
    for name in HIT_RULES:
        selected = [r for r in rows if r["selection"][name]]
        rules[name] = dict(selected=len(selected), hits=sum(r["metrics"]["first_error"] for r in selected))
    return dict(hypothetical_hits=rules, unique_hits=len({identity(r) for r in rows if r["metrics"]["hit"]}),
                unique_checks=len({identity(r) for r in rows if r["metrics"]["selected"]}),
                action_transition=_transition(rows, actions_only=True),
                hits_action_only=sum(r["metrics"]["selected"] and r["first"]["valid"]
                                     and r["first"]["action"] != r["truth"]["action"] for r in rows),
                first_action=Counter(r["first"]["action"] or "missing" for r in rows),
                final_action=Counter(r["final"]["action"] or "missing" for r in rows),
                selected_transition=_transition([r for r in rows if r["metrics"]["selected"]]),
                unselected_transition=_transition([r for r in rows if not r["metrics"]["selected"]]),
                disagreements=_transition([r for r in rows if r["metrics"]["disagreement"]]))


def _reuse(rows):
    arm = rows[0]["arm"]
    sessions = len({r["session_id"] for r in rows})
    uses_packet = arm not in ("no_examples", "docs")
    uses_errors = arm.endswith("_targeted") or arm == "frequency_then_number"
    return dict(example_messages=sum(1 for g in _group(rows, "session_id").values()
                                     if uses_packet and g[0]["io"]["hint_bytes"]),
                ranking_sessions=sessions if uses_errors else 0,
                ranking_blocks=len(rows) // 8 if uses_errors else 0,
                unseen_assignments=sum(r["selection"]["unseen"] for r in rows) if uses_errors else 0,
                repeated_event_checks=sum(r["metrics"]["selected"] for r in rows)
                - len({identity(r) for r in rows if r["metrics"]["selected"]}))


def _method(rows):
    return dict(**_totals(rows), io=_resources(rows), donor_reuse=_reuse(rows), **_diagnostics(rows),
                by_family={f: _totals(g) for f, g in _group(rows, "family").items()},
                by_repeat={rep: _totals(g) for rep, g in _group(rows, "repeat").items()})


def _paired(rows, control):
    table = {(r["arm"], *identity(r), r["repeat"]): r for r in rows}
    for key in sorted(k[1:] for k in table if k[0] == CANDIDATE):
        a, b = (table[(arm, *key)]["metrics"] for arm in (CANDIDATE, control))
        yield dict(family=key[0], event=key[1], repeat=key[2],
                   candidate=a["success"], control=b["success"],
                   candidate_critical=a["critical"], control_critical=b["critical"])


def _effects(by_family):
    values = list(by_family.values())
    return dict(effect=mean(values), by_family=by_family, wins=sum(x > 0 for x in values),
                range=[min(values), max(values)],
                omit_family={k: mean(v for f, v in by_family.items() if f != k)
                             for k in by_family if len(values) > 1})


def _compare(pairs):
    by_family = {}
    for family, rows in _group(pairs, "family").items():
        by_family[family] = mean(mean(p["candidate"] - p["control"] for p in group)
                                 for group in _group(rows, "event").values())
    return _effects(by_family)


def _factorial(methods, families, field):
    effects = defaultdict(dict)
    for f in families:
        a, b, c, d = (methods[k]["by_family"][f][field] for k in ARMS[:4])
        for name, effect in {
            "contrast_with_self": c - a, "contrast_with_targeting": d - b,
            "targeting_with_diverse": b - a, "targeting_with_contrast": d - c,
            "contrast": ((c - a) + (d - b)) / 2, "targeting": ((b - a) + (d - c)) / 2,
            "combined": d - a, "interaction": (d - c) - (b - a),
        }.items():
            effects[name][f] = effect
    return {name: _effects(by_family) for name, by_family in effects.items()}


def _equivalence(rows):
    # Первый текст и реально полученные наблюдения; одинаковый текст не образует эффект материала.
    pairs = defaultdict(Counter)
    for session in _group(rows, "session_id").values():
        r = session[0]
        if r["arm"] not in ARMS[:4]:
            continue
        peers = [x for x in rows if x["repeat"] == r["repeat"] and identity(x) == identity(r)
                 and x["arm"] in ARMS[:4] and x["arm"] > r["arm"]]
        for peer in peers:
            counts = pairs[r["arm"] + ":" + peer["arm"]]
            counts["sessions"] += 1
            counts["same_initial"] += int(r["input_hash"] == peer["input_hash"])
            counts["same_followup"] += int(r["io"]["followup_hash"] == peer["io"]["followup_hash"])
    return dict(pairs)


def _lines(path, rows):
    path.write_text("".join(compact(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def export(rows, control, out_dir):
    """Выгрузка от назначений до пар для paired.py. Выбор контроля не повторяется."""
    if control not in CONTROLS:
        raise ValueError("неизвестный контроль")
    rows = read_rows(rows) if isinstance(rows, (str, Path)) else list(rows)
    families = _validate(rows)
    rows.sort(key=lambda r: (r["arm"], identity(r), r["repeat"]))
    methods = {arm: _method(group) for arm, group in _group(rows, "arm").items()}
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    comparisons = {}
    for arm in CONTROLS:
        pairs = list(_paired(rows, arm))
        comparisons[arm] = _compare(pairs)
        _lines(output / f"observed-{arm}.jsonl", pairs)
    _lines(output / "critical.jsonl", (r for r in rows if r["metrics"]["critical"]))
    _lines(output / "disagreements.jsonl", (r for r in rows if r["metrics"]["disagreement"]))
    summary = dict(control=control, candidate=CANDIDATE, families=families, methods=methods,
                   primary=comparisons[control], comparisons=comparisons,
                   factorial=_factorial(methods, families, "rate"),
                   first_factorial=_factorial(methods, families, "first_rate"),
                   equal_inputs=_equivalence(rows))
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True,
                                                     indent=2, allow_nan=False) + "\n",
                                          encoding="utf-8", newline="\n")
    return summary
