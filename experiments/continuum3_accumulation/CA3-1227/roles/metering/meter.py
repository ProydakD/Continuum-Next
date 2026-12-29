"""Независимая сверка открытых пакетов; без импорта стенда и доступа к профилям."""
import argparse
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent
ARMS = ("A", "B", "C", "D")
PROBES = (*ARMS, "D0", "D10")
IO = ("inputTokens", "cachedInputTokens", "cacheWriteInputTokens", "outputTokens",
      "reasoningOutputTokens", "totalTokens")
GROUPS = ("file", "check", "mem_read", "mem_schema", "mem_write", "mem_other")
PRICES = ("shadow_usd", "cold_usd")
METRICS = (*IO, *PRICES, "usage_events", "first_input", "first_cached", "actions", "writes",
           "wall_ms", "dispatch_wait_ms", "copy_ms", "mem_start_ms", "mem_stop_ms",
           "mem_calls_ms", "mem_service_ms", "model_ms", "turn_ms", "check_ms",
           "pre_model_ms", "other_pre_model_ms", "post_model_ms", "working_bytes")
FORECAST = (*IO, *PRICES, "wall_ms", "mem_service_ms", "usage_events")
FILES = ("response.json", "trace.jsonl", "request.json", "patch.diff")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def summarize(values):
    seq = sorted(values)
    if not seq:
        return None
    return dict(n=len(seq), total=sum(seq), mean=mean(seq), median=median(seq),
                p95=seq[math.ceil(0.95 * len(seq)) - 1], min=seq[0], max=seq[-1])


def shadow(u, rates):
    # Тариф выбирается на событие usage, а не по накопленному итогу сеанса.
    if any(u.get(k) is None for k in IO) or u["cacheWriteInputTokens"] != 0:
        return None, None
    i, c, o = u["inputTokens"], u["cachedInputTokens"], u["outputTokens"]
    if i > rates["limit_input_short"]:
        return None, None
    p = rates["short"]
    cold = i * p["input"] + o * p["output"]
    return ((cold - c * (p["input"] - p["cache_read"])) / 1e6, cold / 1e6)


def check_tokens(obj):
    for k in IO:
        v = obj.get(k)
        require(v is None or (type(v) is int and v >= 0), "negative/noninteger token count")
    for child, parent in (("cachedInputTokens", "inputTokens"),
                          ("reasoningOutputTokens", "outputTokens")):
        if obj.get(child) is not None and obj.get(parent) is not None:
            require(obj[child] <= obj[parent], child + " exceeds parent")
    if all(obj.get(k) is not None for k in ("inputTokens", "outputTokens", "totalTokens")):
        require(obj["totalTokens"] == obj["inputTokens"] + obj["outputTokens"], "invalid I+O")


def usage_totals(events, final, rates):
    final = final or {}
    if not events:
        return dict(dict.fromkeys(IO), usage_events=0, first_input=None, first_cached=None,
                    max_input=None, shadow_usd=None, cold_usd=None)
    check_tokens(final)
    sums = dict.fromkeys(IO, 0)
    for event in events:
        last, total = event["last"], event["total"]
        check_tokens(last)
        check_tokens(total)
        for k in IO:
            if None in (sums[k], last.get(k), total.get(k)):
                sums[k] = None
            else:
                sums[k] += last[k]
                require(sums[k] == total[k], "cumulative mismatch " + k)
    for k in IO:
        if final.get(k) is None:
            sums[k] = None
        elif sums[k] is not None:
            require(sums[k] == final[k], "final mismatch " + k)
    prices = [shadow(e["last"], rates) for e in events]
    known = None not in sums.values() and all(v is not None for v, _ in prices)
    first = events[0]["last"]
    return dict(sums, usage_events=len(events), first_input=first.get("inputTokens"),
                first_cached=first.get("cachedInputTokens"),
                max_input=max((e["last"].get("inputTokens") or 0) for e in events)
                if sums["inputTokens"] is not None else None,
                shadow_usd=sum(v for v, _ in prices) if known else None,
                cold_usd=sum(v for _, v in prices) if known else None)


def group(name, result, confirmed):
    if name in ("read_file", "edit_file"):
        return "file"
    if name == "run_checks":
        return "check"
    if confirmed:
        return "mem_write"
    if isinstance(result, dict) and "inputSchema" in result:
        return "mem_schema"
    if name in ("handoff_write", "handoff_edit", "handoff_section", "mempalace_add_drawer",
                "mempalace_update_drawer", "continuum_remember"):
        return "mem_write"
    if name in ("continuum_context", "continuum_project", "continuum_recall",
                "handoff_read", "handoff_search", "mempalace_search", "mempalace_get_drawer"):
        return "mem_read"
    return "mem_other"


def calls_and_usage(trace, response, request, rates):
    names = {t["name"] for t in request["tools"]}
    pending, calls, sequence, usage = {}, [], [], []
    serialized = True
    writes = list(response["writes"])
    for row in trace[3:-1]:
        event, body = row["event"], row["body"]
        if event == "request":
            serialized &= not pending
            index = body["index"]
            require(index == len(calls) + len(pending) + 1 and body["name"] in names,
                    "invalid call index/name")
            pending[index] = row
        elif event == "response":
            begin = pending.pop(body["index"])
            name, args = begin["body"]["name"], begin["body"]["arguments"]
            require(name == body["name"], "mismatched response")
            result = body.get("result")
            receipt = dict(operation=name, parameters=digest(canonical(args)),
                           confirmation=digest(canonical(result)))
            matched = receipt in writes
            if matched:
                writes.remove(receipt)
            bucket = group(name, result, matched)
            error = bool(body.get("error") or (isinstance(result, dict) and result.get("error")))
            calls.append(dict(group=bucket, elapsed_ms=row["ms"] - begin["ms"],
                              error=error, write=matched))
            sequence.append(bucket)
        elif event == "usage":
            usage.append(body)
            sequence.append("usage")
        else:
            raise ValueError("unexpected trace event " + event)
    require(not pending and not writes and len(calls) == response["final"]["actions"],
            "unpaired calls / missing write evidence")
    tokens = usage_totals(usage, response["final"].get("usage"), rates)
    # Не приписывать AI-вызовы инструменту без однозначного чередования событий.
    paired = serialized and sequence == [x for c in calls for x in (c["group"], "usage")] + ["usage"]
    groups = {}
    for bucket in (*GROUPS, "final"):
        idx = [j for j, c in enumerate(calls) if c["group"] == bucket]
        g = dict(calls=len(idx), ms=sum(calls[j]["elapsed_ms"] for j in idx),
                 errors=sum(calls[j]["error"] for j in idx),
                 writes=sum(calls[j]["write"] for j in idx))
        if paired and tokens["shadow_usd"] is not None:
            steps = [usage[j]["last"] for j in idx] if bucket != "final" else [usage[-1]["last"]]
            g.update({k: sum(s[k] for s in steps) for k in IO})
            g["shadow_usd"] = sum(shadow(s, rates)[0] for s in steps)
        groups[bucket] = g
    return dict(tokens, actions=len(calls), groups=groups, writes=len(response["writes"]),
                aligned_usage=paired, check_ms=groups["check"]["ms"],
                mem_calls_ms=sum(g["ms"] for k, g in groups.items() if k.startswith("mem_")))


def packet(job, design, raw, rates, seen):
    request = json.loads(raw["request.json"])
    response = json.loads(raw["response.json"])
    for filename in FILES[1:]:
        require(response["artifacts"][filename] == digest(raw[filename]), "hash " + filename)
    lines = raw["trace.jsonl"].splitlines()
    trace = list(map(json.loads, lines))
    require([t["event"] for t in trace[:3]] == ["issued", "thread", "started"]
            and trace[-1]["event"] == "complete", "incomplete event sequence")
    previous = None
    for line, event in zip(lines, trace):
        require(event["previous"] == previous, "trace hash chain")
        previous = digest(line)
    issue, thread, start = [t["body"] for t in trace[:3]]
    require(issue["assignment"] == response["assignment"] == job["id"] and
            issue["session"] == response["session"] and
            all(issue[k] == job[k] for k in ("judge", "snapshot", "task")), "assignment identity")
    require(response["thread_settings"] == thread and start["prompt_hash"] ==
            digest(request["invitation"].encode()), "thread/prompt mismatch")
    config = request["config"]
    require(config["model"] == issue["model"] == thread["model"] == design["model"] and
            config["reasoning_effort"] == issue["effort"] == thread["effort"] == "xhigh" and
            config["fork_turns"] == issue["fork_turns"] == "none" and
            thread["ephemeral"] is True and thread["isolated"] is True and
            thread["parent"] is None and thread["initial_turns"] == thread["inherited_files"] == 0,
            "configuration mismatch")
    for field, uid in (("session", issue["session"]), ("thread", thread["session"]),
                       ("turn", start["turn"])):
        require(uid and uid not in seen[field], "duplicate " + field)
        seen[field].add(uid)
    final, t = response["final"], response["timing"]
    require(trace[-1]["body"] == final, "inconsistent final")
    begin = issue["started_ms"]
    stamps = [begin, t["thread_start"], t["copy_start"], t["copy_end"], t["memory_start"],
              t["memory_ready"], t["model_start"], t["model_end"], t["memory_close"],
              t["memory_closed"], t["client_closed"], t["end"]]
    clocks = [begin, *(e["ms"] for e in trace), t["end"]]
    require(stamps == sorted(stamps) and clocks == sorted(clocks) and t["end"] > begin and
            t["model_start"] <= trace[2]["ms"] <= trace[-1]["ms"] <= t["model_end"],
            "time order")
    counts = calls_and_usage(trace, response, request, rates)
    startup = t["memory_ready"] - t["memory_start"]
    stop = t["memory_closed"] - t["memory_close"]
    pre = t["model_start"] - begin
    post = t["end"] - t["model_end"]
    residual = pre - (t["thread_start"] - begin) - (t["copy_end"] - t["copy_start"]) - startup
    return dict(counts, state="observed", status=final["status"], started_ms=begin, ended_ms=t["end"],
                dispatch_wait_ms=t["thread_start"] - begin, copy_ms=t["copy_end"] - t["copy_start"],
                pre_model_ms=pre, other_pre_model_ms=residual, post_model_ms=post,
                mem_start_ms=startup, mem_stop_ms=stop, model_ms=t["model_end"] - t["model_start"],
                mem_service_ms=startup + stop + counts["mem_calls_ms"], turn_ms=final["duration_ms"],
                wall_ms=t["end"] - begin, working_bytes=response.get("working_bytes"),
                patch_bytes=len(raw["patch.diff"]), refusal=(final.get("final") or "").strip().startswith("ОТКАЗ"),
                request_bytes=len(raw["request.json"]), tools_bytes=len(canonical(request["tools"])),
                backend_confirmed=None, success=None, cost_microusd=None, memory_microusd=None)


def read_run(root, run, rates, versions, seen, through):
    require(bool(re.fullmatch(r"(cal|ref|dev)[0-9]+", run)), "only open development runs")
    directory = root / "reg" / run
    meta = (directory / "design.json").read_bytes()
    design = json.loads(meta)
    require(design["run"] == run and design["stage"] == "dev" and design["projects"] == ["mi"]
            and design["mode"] in ("warmup", "refusal", "dev"), "not an open mi run")
    require(design["model"] == rates["model"] and design["effort"] == "xhigh" and
            design["fork_turns"] == "none" and design["cost_basis"] == rates["policy"] and
            design["baseline"] == versions["base"], "design mismatch")
    plan = (directory / "plan.jsonl").read_bytes()
    records = []
    for job in map(json.loads, plan.splitlines()):
        uid = job["id"]
        require(re.fullmatch(r"[a-f0-9]{64}", uid) and uid[:20] not in seen["prefix"],
                "invalid or repeated assignment")
        seen["prefix"].add(uid[:20])
        require(job["project"] == "mi" and job["arm"] in PROBES and
                job["role"] in ("main", "probe", "rebuild"), "unexpected plan cell")
        row = dict(run=run, mode=design["mode"], **{k: job[k] for k in
                   ("id", "project", "role", "arm", "wave", "step", "slot", "position")})
        records.append(row)
        if through and design["mode"] == "dev" and job["wave"] > through:
            row["state"] = "outside_cut"
            continue
        path = root / "raw" / run / "packets" / uid[:20]
        raw = {f: (path / f).read_bytes() for f in FILES if (path / f).is_file()}
        row["sha256"] = {f: digest(b) for f, b in raw.items()}
        if len(raw) != len(FILES):
            row["state"] = "partial" if raw else "unobserved"
            row["missing"] = sorted(set(FILES) - raw.keys())
            continue
        try:
            row.update(packet(job, design, raw, rates, seen))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as err:
            row.update(state="invalid", error=str(err)[:160])
    return records, dict(design=digest(meta), plan=digest(plan))


def calendar(rows):
    if not rows:
        return None
    changes = Counter()
    for r in rows:
        changes[r["started_ms"]] += 1
        changes[r["ended_ms"]] -= 1
    load = Counter()
    current, previous = 0, min(changes)
    for time in sorted(changes):
        load[current] += time - previous
        current += changes[time]
        previous = time
    span = max(changes) - min(changes)
    work = sum(r["wall_ms"] for r in rows)
    require(work == sum(k * v for k, v in load.items()), "calendar imbalance")
    return dict(first_ms=min(changes), last_ms=max(changes), span_ms=span, work_ms=work,
                active_ms=span - load[0], average_active=work / span,
                concurrency_ms=dict(sorted(load.items())), peak=max(load))


def aggregate(rows):
    observed = [r for r in rows if r["state"] == "observed"]
    priced = [r for r in observed if r["shadow_usd"] is not None]
    matched = [r for r in priced if r["aligned_usage"]]
    groups = {}
    for key in (*GROUPS, "final"):
        groups[key] = {k: sum(r["groups"][key][k] for r in observed)
                       for k in ("calls", "ms", "errors", "writes")}
        if matched:
            groups[key].update({k: sum(r["groups"][key][k] for r in matched)
                                for k in (*IO, "shadow_usd")})
    stats = {k: summarize(r[k] for r in observed if r[k] is not None) for k in METRICS}
    complete_io = [r for r in observed if None not in [r[k] for k in IO]]
    i = sum(r["inputTokens"] for r in complete_io)
    c = sum(r["cachedInputTokens"] for r in complete_io)
    first = sum(r["first_input"] for r in complete_io)
    hit = sum(r["first_cached"] for r in complete_io)
    return dict(planned=len(rows), states=dict(Counter(r["state"] for r in rows)),
                observed=len(observed), fully_counted=len(complete_io), priced=len(priced),
                usage_aligned_priced=len(matched), judged_known=0, full_cost_known=0,
                statuses=dict(Counter(r["status"] for r in observed)),
                refusal_labels=sum(r["refusal"] for r in observed),
                nonempty_patches=sum(bool(r["patch_bytes"]) for r in observed),
                stats=stats, groups=groups, calendar=calendar(observed),
                cache_fraction=c / i if i else None, first_cache_fraction=hit / first if first else None,
                later_cache_fraction=(c - hit) / (i - first) if i > first else None,
                max_request_input=max((r["max_input"] for r in complete_io), default=None),
                per_success=None, subscription_usd=None, full_cost_usd=None, E=None, payback=None)


def breakdown(records):
    cells = defaultdict(list)
    waves = defaultdict(list)
    for r in records:
        cells[r["role"] + "/" + r["arm"]].append(r)
        waves[r["wave"]].append(r)
    result = aggregate(records)
    result["by_cell"] = {name: aggregate(rows) for name, rows in sorted(cells.items())}
    result["waves"] = {wave: dict(planned=len(rows),
                                 calendar=calendar([r for r in rows if r["state"] == "observed"]))
                       for wave, rows in sorted(waves.items())}
    return result


def tolerance(b, d):
    require(b > 0 and d > 0, "positive prices required")
    ratio = d / b
    limits = {}
    for pct in (0, 5, 10, -15):
        factor = 1 + pct / 100
        hurdle = ratio / factor
        best_b = min(math.floor(200 / hurdle + 1e-10), 200 if pct == -15 else 180)
        limits[str(pct)] = dict(max_D_equal_success_usd=b * factor, excess_usd=d - b * factor,
                                min_D_over_B_success=hurdle, best_B_if_200_D=best_b,
                                D_reduction_pct_equal_success=100 * max(0, 1 - factor / ratio),
                                cost_only_if_equal=ratio <= factor)
    return dict(B_per_job_usd=b, D_per_job_usd=d, ratio=ratio,
                E_if_equal_pct=100 * (1 - ratio), price_limits_pct=limits)


def sensitivities(rows):
    result = {}
    for role in ("main", "probe"):
        pairs = defaultdict(dict)
        for r in rows:
            if r["role"] == role and r["arm"] in ("B", "D"):
                pairs[r["wave"]][r["arm"]] = r
        covered = [p for p in pairs.values() if len(p) == 2 and
                   all(x["state"] == "observed" and x["shadow_usd"] is not None for x in p.values())]
        if covered:
            scenarios = {k: tolerance(*(mean(p[a][k] for p in covered) for a in ("B", "D")))
                         for k in PRICES}
            result[role] = dict(paired=len(covered), planned=len(pairs), **scenarios)
    return result


def startup(root, versions):
    out = {}
    for src in ("controls/proof.json", "continuum/probe.report.json"):
        raw = (root / "roles" / src).read_bytes()
        doc = json.loads(raw)
        require(doc["result"] == "PASS", "failed setup diagnostic")
        if src.startswith("controls"):
            require(doc["hashes"]["MiniLM"] == versions["minilm"] and
                    all(versions["c"]["packages"][k] == v
                        for k, v in doc["load_only"]["packages"].items()), "control versions")
        else:
            require(doc["versions"]["git_head"] == versions["base"] and
                    doc["versions"]["continuum_next"] == versions["d"]["packages"]["continuum-next"],
                    "D version")
        samples = defaultdict(list)
        for item in doc["sessions"]:
            value = item["start_ms"] if "start_ms" in item else 1000 * item["startup_seconds"]
            samples[item["arm"]].append(value)
        out[src] = dict(sha256=digest(raw), start_ms={a: summarize(v) for a, v in samples.items()},
                        load_only=doc.get("load_only"), elapsed_ms=doc.get("elapsed_ms"))
    return out


def projection(records, rates):
    # Замороженный ориентир — warmup. Второй сценарий обновляется только по целым волнам dev.
    def usable(rows):
        return rows and all(r["state"] == "observed" and r["shadow_usd"] is not None for r in rows)

    cal = [r for r in records if r["mode"] == "warmup"]
    if not usable(cal) or sorted(r["arm"] for r in cal) != list(ARMS):
        return {"blocked": "requires exactly one complete priced warmup A-D"}
    refuse = [r for r in records if r["mode"] == "refusal"]
    waves = defaultdict(list)
    for r in records:
        if r["mode"] == "dev":
            waves[r["run"], r["wave"]].append(r)
    dev = [r for rows in waves.values() if usable(rows) for r in rows]
    base = {r["arm"]: r for r in cal}
    hourly = rates["sensitivity"]
    calendar_ms = calendar(cal)["span_ms"]

    def scenario(samples):
        cells = {}
        for role, arms in (("main", ARMS), ("probe", PROBES), ("rebuild", ("D10",))):
            for arm in arms:
                key = role + "/" + arm
                source = key
                selected = [r for r in samples if r["role"] == role and r["arm"] == arm]
                if not selected:
                    proxy = arm if arm in ARMS else "D"
                    selected = [r for r in samples if r["role"] == "main" and r["arm"] == proxy]
                    source = "main/" + proxy
                if not selected:
                    selected = [base[proxy]]
                    source = "warmup/" + proxy
                else:
                    source = "dev/" + source
                cells[key] = dict(source=source, n=len(selected),
                                  **{k: mean(r[k] for r in selected) for k in FORECAST})

        def component(role, units):
            members = [r for k, r in cells.items() if k.startswith(role + "/")]
            return dict(jobs=units * len(members), **{
                k: units * sum(r[k] for r in members) for k in FORECAST})

        def model(mains, probes, rebuilds):
            parts = dict(main=component("main", mains), probe=component("probe", probes),
                         rebuild=component("rebuild", rebuilds))
            total = {k: sum(p[k] for p in parts.values()) for k in (*FORECAST, "jobs")}
            main = max(cells["main/" + a]["wall_ms"] for a in ARMS)
            probe = max(cells["probe/" + a]["wall_ms"] for a in PROBES)
            joint = max(main, cells["rebuild/D10"]["wall_ms"])
            barrier = ((mains - rebuilds) * main + probes * probe + rebuilds * joint) / 3.6e6
            work = total["wall_ms"] / 3.6e6
            hours = total["jobs"] * 2 * 5 / 60
            unit = total["shadow_usd"] / total["jobs"]
            return dict(parts=parts, total=total, worker_hours=work, barrier_hours=barrier,
                        machine_scenario_usd=barrier * hourly["compute_hour"],
                        review_5min_person_hours=hours, review_5min_usd=hours * hourly["human_hour"],
                        review_1_10min_hours=[hours / 5, hours * 2],
                        api_limit_fraction=rates["api_max_usd"] / total["shadow_usd"],
                        api_limit_jobs_mean_mix=math.floor(rates["api_max_usd"] / unit))

        field = {str(n): model(200 * n, 40 * n, 40 * n) for n in (1, 5)}
        dev_budget = model(25, 16, 10)
        if usable(refuse) and sorted(r["arm"] for r in refuse) == list(ARMS):
            extra = {}
            for n, result in field.items():
                jobs = dev_budget["total"]["jobs"] + 8 + 2 * result["total"]["jobs"]
                review = jobs * 2 * 5 / 60
                extra[n] = dict(jobs=jobs, review_person_hours=review,
                                review_usd=review * hourly["human_hour"],
                                barrier_hours=dev_budget["barrier_hours"] + 2 * result["barrier_hours"]
                                + (calendar_ms + calendar(refuse)["span_ms"]) / 3.6e6,
                                shadow_usd=dev_budget["total"]["shadow_usd"]
                                + 2 * result["total"]["shadow_usd"]
                                + sum(r["shadow_usd"] for r in cal + refuse))
        else:
            extra = None
        return dict(cells=cells, field=field, dev206=dev_budget,
                    dev214_plus_field_and_full_repeat=extra)

    result = {"calibration": scenario([])}
    if dev:
        result["completed_dev_waves"] = scenario(dev)
    return result


def rounded(obj):
    if isinstance(obj, dict):
        return {k: rounded(v) for k, v in obj.items()}
    if isinstance(obj, (tuple, list)):
        return [rounded(v) for v in obj]
    return round(obj, 9) if isinstance(obj, float) else obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE.parents[1])
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument("--through", type=int, help="Ограничение по номеру волны только для dev.")
    parser.add_argument("--tag", default="meter")
    args = parser.parse_args()
    require(re.fullmatch(r"[a-z0-9_-]+", args.tag), "invalid report name")
    require(args.through is None or args.through > 0, "positive wave required")
    root = args.root.resolve(strict=True)
    require(len(set(args.runs)) == len(args.runs), "repeated run")
    rates_raw = (root / "reg/rates.json").read_bytes()
    versions_raw = (root / "reg/versions.json").read_bytes()
    rates, versions = json.loads(rates_raw), json.loads(versions_raw)
    require(rates["policy"] == "shadow-v1-full-cost-unavailable" and
            rates["api_dispatch_enabled"] is False, "economic policy changed")
    hashes = dict(rates=digest(rates_raw), versions=digest(versions_raw),
                  script=digest(Path(__file__).read_bytes()))
    seen = defaultdict(set)
    records, runs = [], {}
    for run in args.runs:
        rows, hashes[run] = read_run(root, run, rates, versions, seen, args.through)
        records.extend(rows)
        runs[run] = breakdown(rows)
        runs[run]["conditional_thresholds"] = sensitivities(rows)
    lines = b"".join(canonical(rounded(row)) + b"\n" for row in records)
    hashes["ledger"] = digest(lines)
    report = dict(runs=runs, through=args.through, combined=aggregate(records),
                  source_sha256=hashes, setup_examples=startup(root, versions),
                  forecast=projection(records, rates), rates=rates,
                  api_dispatch_usd_by_policy=0, pre_issue_queue_ms=None, hidden_judge_ms=None)
    (HERE / (args.tag + ".ledger.jsonl")).write_bytes(lines)
    output = HERE / (args.tag + ".json")
    output.write_text(json.dumps(rounded(report), indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8", newline="\n")
    print(output.name, hashes["ledger"])
    for run, row in runs.items():
        print(run, row["states"], "priced:", row["priced"], "of", row["planned"])
    if any(r["state"] == "invalid" for r in records):
        raise SystemExit(2)
    if any(r["state"] != "outside_cut" and
           (r["state"] != "observed" or r["shadow_usd"] is None) for r in records):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
