"""II: локальная сверка первичных тел и квитанций. Не вызывает транспорт."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
import re

from run import W, F, check, sha, line, blind, lock, projects
from experiments.continuum3_v4 import pilot_forms as forms, solver as s
from experiments.continuum3_v4.memory import Memory


def side(task, digits):
    if len(digits) == 1:
        return digits[0]
    value = 3 * task["start"] + sum(digits) + sum(digits[2:4])
    return int(value % 5 in (2, 3, 4))


def masked(body):
    # Убираем ровно исходные результаты испытаний и выведенные из них цифры.
    obj = json.loads(body)
    prefix, history = obj["input"].split("\nHistory: ")
    history = re.sub(r'("y":|observed )\d', r'\1_', history)
    history = re.sub(r'"rule":"\d+"', '"rule":"_"', history)
    obj["input"] = prefix + "\nHistory: " + history
    return line(obj)


def decode(records, task):
    entries = [e for e in records if e["scope"] == task["scope"] and e["version"] == task["version"]
               and (len(task["stages"]) > 1 or e["x"] == task["start"])]
    sources = {e["stage"]: e for e in entries}
    ordered = [sources[k] for k in task["stages"]]
    assert len(entries) == len(sources) == len(ordered)
    digits = [e["y"] if len(entries) == 1 else (e["y"] - e["x"]) % 5 for e in ordered]
    return ordered, digits


def restore(folder, task, records):
    with Memory(folder, "FULL", batch_size=32, page_size=4) as m:
        for e in records:
            m.put(e["id"], e)
        m.restart()
        assert not m.keys("rule")
        rule = s.resolve_ii(task, m)
        m.restart()
        assert rule == s.resolve_ii(task, m)
        assert len(m.keys("rule")) == int(rule["reason"] == "unique")
        return rule


def run(out, emit):
    base = F / "pilot"
    plan = json.loads(check(base / "plan.json", lock["plan_file"]))
    check(W / "token-cache/fb374d419588a4632f3f557e76b4b70aebbca790",
          "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d")
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    assignment = {(a["project"], a["mirror"], a["branch"]): a["sha256"]
                  for a in plan["assignments"] + plan["local_assignments"]}
    counts, statuses, pairs, coverage = Counter(), Counter(), Counter(), Counter()
    seen, groups = set(), defaultdict(list)
    assert len(assignment) == 364
    slots = {r["sha256"]: r for r in plan["slots"]}
    receipts = {name[:-5]: json.loads(check(base / "receipts" / name, digest))
                for name, digest in blind["pilot"]["receipts"].items()}
    assert set(slots) == set(receipts) and len(slots) == len(plan["slots"]) == 200
    assert len(set(r["request_id"] for r in receipts.values())) == len(slots)
    assert len(set(r["response_id"] for r in receipts.values())) == len(slots)
    for k, r in receipts.items():
        assert r["body_sha256"] == k and r["slot"] == "ii-" + k
        assert r["model"] == plan["config"]["model"] and r["effort"] == plan["config"]["effort"]
        assert r["http_status"] == 200 and r["tier"] == "default"
        statuses[r["status"]] += 1
        if r["status"] == "incomplete":
            assert r["usage"]["output_tokens"] == plan["config"]["max_output_tokens"]
            counts["incomplete_with_partial_output"] += bool(r["output"])
    for i, p, h in projects("II"):
        t, g = p["task"], p["group"]
        rendered, _, _ = forms.forms(p, plan["config"], out)
        a, b = p["mirrors"]
        changed = [j for j in range(13) if a[j] != b[j]]
        assert len(changed) == 1
        changed = changed[0]
        assert dict(a[changed], y=b[changed]["y"]) == b[changed]
        support, _ = decode(a, t)
        groups[g].append([changed] + [a.index(e) for e in support])
        controls, scores, dimensions, service = [], defaultdict(list), {}, {}
        for m, (bodies, _) in enumerate(rendered):
            records = p["mirrors"][m]
            evidence, digits = decode(records, t)
            candidate = side(t, digits)
            winner = next(pr["id"] for pr in t["probes"] if pr["side"] == candidate)
            assert "".join(map(str, digits)) == h["mirrors"][m]["rule"]
            controls.append(candidate)
            assert s.choose_ii(t, records) == winner
            permuted = dict(t, probes=[dict(pr, id="p" + str(991 + j))
                                      for j, pr in enumerate(reversed(t["probes"]))])
            reordered = [dict(e, id=f"e{100 + j}", session=f"s{800 - j}")
                         for j, e in enumerate(reversed(records))]
            renamed = s.choose_ii(permuted, reordered)
            assert next(pr["side"] for pr in permuted["probes"] if pr["id"] == renamed) == candidate
            counts["renamed"] += 1
            for j, victim in enumerate(evidence):
                noise = next(e for e in records if e not in evidence and len(line(e)) == len(line(victim)))
                missing = [e for e in records if e != victim]
                filtered = [e for e in records if e != noise]
                assert s.choose_ii(t, missing) is None and s.choose_ii(t, filtered) == winner
                assert {side(t, digits[:j] + [k] + digits[j + 1:])
                        for k in range(2 if g == "A" else 5)} == {0, 1}
                counts["matched_masks"] += 1
                if i in (0, 13):
                    assert restore(out / f"{i}-{m}-{j}-lost", t, missing)["reason"] == "ambiguous"
                    assert restore(out / f"{i}-{m}-{j}-noise", t, filtered)["rule"] == h["mirrors"][m]["rule"]
                    counts["store_pairs"] += 1
            headers = set()
            for mode, body in bodies.items():
                k = assignment[p["project"], m, mode]
                path = "requests" if mode in forms.MODES else "local"
                assert check(base / path / (k + ".json"), k) == body
                obj = json.loads(body)
                header, history = obj["input"].split("\nHistory: ")
                headers.add(line(dict(obj, input=header)))
                if mode == "TXT":
                    assert forms.read_text(history) == records
                if mode == "ONE":
                    assert forms.read_text(history) == [max(evidence, key=lambda e: int(e["session"][1:]))]
                if mode == "FULL":
                    doc = json.loads(history)
                    assert doc["records"] == records
                    assert doc["derivation"] == dict(rule="".join(map(str, digits)), version=t["version"],
                            stages=t["stages"], scope=t["scope"], support=[e["id"] for e in evidence])
                    assert body == bodies["JOURNAL_RULE"]
                    counts["identical_plain_journal"] += 1
                    if g == "A":
                        assert int(doc["derivation"]["rule"]) == candidate == evidence[0]["y"]
                        counts["A_direct_copy"] += 1
                if mode not in forms.MODES:
                    continue
                dims = len(body), len(enc.encode_ordinary(body.decode())), len(enc.encode_ordinary(obj["input"]))
                assert dims == tuple(slots[k][f] for f in ("bytes", "tokens", "prompt_tokens"))
                dimensions[m, mode] = dims
                r = receipts[k]
                service[m, mode] = r["usage"]["input_tokens"]
                if k not in seen:
                    coverage[g + "." + mode + "." + r["status"]] += 1
                    seen.add(k)
                correct = None
                if r["status"] == "completed":
                    assert len(r["output"]) == 1
                    actual = json.loads(r["output"][0])
                    assert list(actual) == ["probe_id"] and actual["probe_id"] in [v["id"] for v in t["probes"]]
                    correct = actual["probe_id"] == winner
                scores[mode].append(correct)
            assert len(headers) == 1
        assert len(set(controls)) == 2
        for mode, values in scores.items():
            a_body, b_body = (x[0][mode] for x in rendered)
            assert masked(a_body) == masked(b_body)
            assert dimensions[0, mode] == dimensions[1, mode]
            counts["metadata_equal"] += 1
            counts["observed_token_gap"] += int(service[0, mode] != service[1, mode])
            if mode in ("H0", "NOISE"):
                assert a_body == b_body
            if a_body == b_body:
                assert not all(values)
                counts["shared_" + mode] += 1
            label = "missing" if None in values else "correct" if all(values) else "miss"
            pairs[g + "." + mode + "." + label] += 1
        assert dimensions[0, "FULL"] == dimensions[0, "NOISE"]
        counts["noise_token_gap"] += service[0, "FULL"] != service[0, "NOISE"]
        counts["complete_primary"] += all(None not in scores[mode] for mode in ("FULL", "TXT"))
        # Контроль намеренно вставленной подсказки: она сохраняется после маскирования.
        wrong = deepcopy(p)
        wrong["task"]["answer"] = controls[0]
        try:
            forms.validate_public(wrong)
            raise AssertionError("hint passed")
        except ValueError:
            counts["hint_blocked"] += 1
        body = json.loads(rendered[0][0]["FULL"])
        body["input"] = f"answer={controls[0]}\n" + body["input"]
        assert masked(line(body)) != masked(rendered[1][0]["FULL"])
        emit(dict(i=i, group=g, positions=groups[g][-1], scores=scores,
                  dimensions=dimensions[0, "FULL"], actual=[service[m, "FULL"] for m in (0, 1)]))
    assert seen == set(slots)
    assert all(sorted(column) == list(range(13)) for rows in groups.values() for column in zip(*rows))
    return dict(counts=counts, receipts=statuses, pairs=pairs, coverage=coverage, tiktoken=tiktoken.__version__)
