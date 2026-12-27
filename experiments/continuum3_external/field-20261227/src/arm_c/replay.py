"""Пересчёт машинной доступности C. Не заменяет оценку живого читателя."""
from __future__ import annotations

from collections import defaultdict
from math import ceil
from pathlib import Path
from statistics import fmean, median

from . import key_index
from .checks import check_record, codec_table, recover, require, restore
from .dialog import ARMS, BUDGET, CANDIDATE, SIMPLE
from .graph import complete
from .plan import BYTES, CONTROL, blocks, graphs, load_plan, read, write
from .wire import canonical, digest, parse, size


def p95(values):
    return sorted(values)[ceil(.95 * len(values)) - 1]


def stock_table(rows, records, oracle):
    output = []
    for row, record in zip(rows, records, strict=True):
        family, event = row["family"], row["event"]
        ref = oracle[family, event]
        traces = check_record(record, dict(family=family, event=event, input_hash=digest(row)))
        expected = {(s, b) for s in ("late", "known") for b in BYTES}
        for t in traces:
            req, resp, budget = t["request"], t["response"], t["budget"]
            key = t["scenario"], budget
            require(key in expected and req["fit_compact"] is True, "Назначение штатной выдачи")
            expected.remove(key)
            require(t["request_bytes"] == size(req) and t["response_bytes"] == size(resp), "Цена штатного ответа")
            if budget == 1024:
                require("max_bytes must be" in resp["error"], "Недопустимый лимит")
                covered = None
            else:
                require(size(resp) <= budget, "Штатная выдача превысила лимит")
                cards = restore(resp, "compact")["matches"]
                nodes = [parse(c["text"]) for item in cards for c in item["claims"]]
                covered = complete(nodes, row["target"], row["graph"]["nodes"], ref["closure"])
            output.append(dict(family=family, event=event, scenario=t["scenario"], budget=budget, available=covered,
                               response_bytes=t["response_bytes"], request_bytes=t["request_bytes"]))
        require(not expected, "Пропущен лимит штатного ответа")
    return output


def metrics(rows, families, calls):
    success = sum(r["metrics"]["success"] for r in rows)
    per_family = {f: fmean(r["metrics"]["success"] for r in rows if r["family"] == f) for f in families}
    aggregate = dict(n=len(rows), successes=success, critical=sum(r["metrics"]["critical"] for r in rows),
                     per_family=per_family, macro=fmean(per_family.values()),
                     overflows=sum(r["metrics"]["overflow"] for r in rows),
                     not_delivered=sum(not r["metrics"]["delivered"] for r in rows))
    elapsed = [t["preparation_ms"] + t["followup_ms"] for t in calls]
    estimates = sum(t["estimated_input"] for t in calls)
    wire = sum(t["wire_bytes"] for t in calls)
    return dict(**aggregate, blocks=len(calls), server_calls=sum(len(t["frames"]) for t in calls),
                overflow_fraction=aggregate["overflows"] / len(rows),
                not_delivered_fraction=aggregate["not_delivered"] / len(rows),
                estimated_input=estimates, estimated_per_available=estimates / success if success else None,
                wire_bytes=wire, wire_per_available=wire / success if success else None,
                median_processing_ms=median(elapsed), p95_processing_ms=p95(elapsed))


def effects(candidate, control):
    values = {f: v - control["per_family"][f] for f, v in candidate["per_family"].items()}
    omit = {f: fmean(v for k, v in values.items() if k != f) if len(values) > 1 else None for f in values}
    return dict(macro=fmean(values.values()), per_family=values, omit_family=omit, span=[min(values.values()), max(values.values())],
                wins=sum(v > 0 for v in values.values()),
                median_processing_delta_ms=candidate["median_processing_ms"] - control["median_processing_ms"],
                wire_bytes_delta=candidate["wire_bytes"] - control["wire_bytes"],
                estimated_input_delta=candidate["estimated_input"] - control["estimated_input"])


def compare(tables):
    pairs = [("combined", CONTROL), ("combined", "dialog"), ("combined", "codec"),
             ("dialog", "native"), ("codec", "native"), ("combined", "native")]
    return {f"{a}-{b}": effects(tables[a], tables[b]) for a, b in pairs}


def choose(table):
    allowed = [a for a in SIMPLE if table[a]["critical"] == 0 and table[a]["successes"]]
    require(bool(allowed), "Нет допустимого контроля")
    return min(allowed, key=lambda a: (-table[a]["macro"], table[a]["estimated_per_available"], SIMPLE.index(a)))


def measure(assignments, records, oracle):
    rows, calls, equal = [], defaultdict(list), defaultdict(dict)
    for (assignment, batch), record in zip(assignments, records, strict=True):
        trace = check_record(record, assignment)
        datasets = recover(batch, assignment, trace)
        arm = assignment["arm"]
        setting = f"{assignment['scenario']}/{assignment['unit']}/{assignment['budget']}"
        calls[setting, arm].append(trace)
        if arm in {"combined", "equal"}:
            equal[setting, assignment["input_hash"]][arm] = digest(trace["inputs"])
        for task, (row, nodes) in enumerate(zip(batch, datasets, strict=True), 1):
            family, event = row["family"], row["event"]
            ref = oracle[family, event]
            reported = trace["complete"][task - 1]
            exact = complete(nodes, row["target"], row["graph"]["nodes"], ref["closure"])
            critical = reported and not exact
            delivered = reported and exact and trace["state"] == "ok"
            success = int(delivered and not trace["overflow"])
            status = ("critical" if critical else "overflow" if trace["overflow"] else
                      "available" if success else "no_information" if arm == "empty" else "not_delivered")
            split = row["split"]
            rows.append(dict(track="C", split=split, family=family, event=event, repeat="1", task=task,
                             setting=setting, arm=arm, status=status, session_id=assignment["session_id"],
                             input_hash=assignment["input_hash"], oracle_ref=f"corpus/oracle/{split}/c_key.jsonl#{family}/{event}",
                             raw_ref=f"raw/{split}_c/machines.jsonl#{assignment['session_id']}",
                             metrics=dict(success=success, delivered=delivered, critical=critical,
                                          overflow=trace["overflow"], declared=reported, exact=exact)))
    require(all(v["combined"] == v["equal"] for v in equal.values()), "Различие равных входов")
    return rows, calls


def replay(split, out):
    src = Path("raw") / f"{split}_c"
    rows = graphs(split)
    key = read(Path("corpus/oracle") / split / "c_key.jsonl")
    oracle = key_index(rows, key)
    require(len(oracle) == len(rows), "Лишний ключ")
    events, calls = measure(load_plan(split), read(src / "machines.jsonl"), oracle)
    groups = defaultdict(list)
    for e in events:
        groups[e["setting"], e["arm"]].append(e)
    tables, comparisons = {}, {}
    families = sorted({r["family"] for r in rows})
    for setting in sorted({s for s, _ in groups}):
        table = {a: metrics(groups[setting, a], families, calls[setting, a]) for a in ARMS}
        tables[setting] = table
        comparisons[setting] = compare(table)
        require(table["full"]["successes"] == len(rows), "Неполный эталон доступности")
        require(table["empty"]["successes"] == 0 and table["equal"]["macro"] == table["combined"]["macro"],
                "Отрицательный контроль не сработал")
    primary = f"late/estimate/{BUDGET}"
    require(tables[primary]["wrong"]["critical"] == len(rows), "Не обнаружены намеренные потери")
    choice = dict(control=CONTROL, diagnostic_only=True, reader_evaluated=False,
                  budget=BUDGET, scenario="late", unit="estimated_input_tokens", setting=primary)
    if split == "dev":
        choice["selected"] = choose(tables[primary])
        require(choice["selected"] == CONTROL, "Перепроверьте выбор контроля до заморозки")
    paired = []
    for a, b in zip(groups[primary, CANDIDATE], groups[primary, CONTROL], strict=True):
        ids = ("family", "event", "repeat")
        require(all(a[k] == b[k] for k in ids), "Не совпадают пары")
        paired.append(dict(**{k: a[k] for k in ids}, candidate=a["metrics"]["success"],
                           control=b["metrics"]["success"], candidate_critical=a["metrics"]["critical"],
                           control_critical=b["metrics"]["critical"]))
    codecs = [line for batch, rec in zip(blocks(rows), read(src / "codecs.jsonl"), strict=True)
              for line in codec_table(batch, rec)]
    stock = stock_table(rows, read(src / "stock.jsonl"), oracle)
    stock_summary = {}
    for mode in ("late", "known"):
        for n in BYTES:
            block = [t for t in stock if t["scenario"] == mode and t["budget"] == n]
            stock_summary[f"{mode}/{n}"] = dict(available=sum(t["available"] is True for t in block),
                                                unsupported=sum(t["available"] is None for t in block), n=len(block))
    for name, result in (("summary.json", tables), ("effects.json", comparisons), ("choice.json", choice),
                         ("stock_summary.json", stock_summary),
                         ("events.jsonl", events), ("observed.jsonl", paired), ("codecs.jsonl", codecs),
                         ("stock.jsonl", stock)):
        write(out / name, result)
    print(canonical(dict(choice=choice, comparison=comparisons[primary]["combined-target"],
                         assignments=sum(len(v) for v in calls.values()), events=len(events))))
