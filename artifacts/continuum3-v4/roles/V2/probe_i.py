"""I. Независимая дешифровка компонент, новые срезы и живой отзыв."""
from collections import Counter
import json

from run import projects, trial, line, sha
from experiments.continuum3_v4 import solver as s, synthesis as exp
from experiments.continuum3_v4.memory import Memory


def component_rule(spec, rows):
    # Только публичные наблюдения; на базисных входах каждая компонента читается напрямую.
    visible = [e for e in rows if (e["version"], e["scope"]) == (spec["version"], spec["scope"])]
    by_x = {tuple(e["x"]): e["y"] for e in visible}
    start = {"threshold": 6, "relay": 0}[spec["family"]]
    return "".join(str(by_x[tuple(x)] - start) for x in spec["probes"])


def rebuild(folder, spec, rows, expected):
    assert not folder.exists()
    with Memory(folder, "FULL", batch_size=32, page_size=3) as m:
        for row in rows:
            exp.publish(m, row)
        m.restart()
        assert m.keys("rule") == []
        assert s.resolve_i(spec, m) == expected
        m.restart()
        assert s.resolve_i(spec, m) == expected
        assert len(m.keys("rule")) == int(expected["reason"] == "unique")
        assert m.audit()["strict"]
    return expected["reason"]


def live(folder, spec, rows, victim, noise):
    key = s.cache_key_i(spec)
    with Memory(folder, "FULL", batch_size=5, page_size=3) as m:
        for row in rows:
            exp.publish(m, row)
        rule = s.resolve_i(spec, m)
        prev = m.record(key)
        m.put("memo", 1, kind="rule", dependencies=[key])
        m.put("independent", 2, kind="rule", dependencies=[noise["id"]])
        revoked = m.revoke(victim["id"])
    with Memory(folder, "FULL", page_size=3) as m:
        assert set(revoked) == {key, victim["id"], "memo"} and m.get("independent") == 2
        assert m.get("memo") is None and s.resolve_i(spec, m)["reason"] == "ambiguous"
        try:
            m.put("memo", 1, kind="rule", dependencies={key: prev["revision"]})
            raise AssertionError("accepted stale dependency")
        except ValueError:
            pass
        fresh = dict(victim, id="fresh-id", session="fresh-measurement")
        exp.publish(m, fresh)
        fixed = s.resolve_i(spec, m)
        m.restart()
        assert fixed["rule"] == rule["rule"] and fresh["id"] in fixed["support"]
        assert victim["id"] not in fixed["support"] and not m.valid(key, prev["revision"])
        assert m.get("memo") is None and m.get("independent") == 2
        return dict(revoked=revoked, old=prev["revision"], new=m.record(key)["revision"],
                    support=fixed["support"], digest=m.audit()["digest"])


def run(out, emit):
    counts = Counter()
    for i, p, h in projects("I"):
        spec = exp.spec_for(p)
        records = p["episodes"]
        rule = component_rule(spec, records)
        assert rule == h["rule"]
        frozen = s.infer_i(spec, records)
        commits = json.loads(trial("I", i, "commitments.json"))
        assert sha(line(frozen).encode()) == commits["FULL"] == commits["INDEX"] == commits["RULES"]
        queries = {k: h[k] for k in ("repeat", "tests", "composition")}
        renamed = [dict(e, id="renamed-" + str(j), session="u" + str(j))
                   for j, e in enumerate(reversed(records))]
        assert s.infer_i(spec, renamed)["rule"] == rule
        counts[p["family"]] += 1
        counts["matched_commits"] += 1
        for j, prev in enumerate(frozen["support"]):
            victim = next(e for e in records if e["id"] == prev)
            noise = next(e for e in records if e["id"] not in frozen["support"]
                         and e["x"] == victim["x"] and len(line(e)) == len(line(victim)))
            lacking = [e for e in records if e != victim]
            clean = [e for e in records if e != noise]
            assert len(line(lacking)) == len(line(clean))
            weak = s.infer_i(spec, lacking)
            assert weak["reason"] == "ambiguous" and len(weak["alternatives"]) == 2
            assert weak["probe"] == victim["x"] and s.infer_i(spec, clean) == frozen
            flipped = dict(victim, y=(13 if p["family"] == "threshold" else 1) - victim["y"])
            corrupt = lacking + [flipped]
            wrong = s.infer_i(spec, corrupt)
            assert wrong["rule"] != rule
            admitted = exp._admit(p, h, corrupt, wrong, s.answer_i(wrong, **queries), queries)
            conflict = s.infer_i(spec, records + [dict(flipped, id="new", session="session")])
            assert conflict["reason"] == "conflict" and not conflict["rule"]
            counts["matched_masks"] += 1
            counts["false_accepted_wrong"] += int(admitted["error"])
            counts["false_same_composition"] += int(admitted["judge"]["composition"])
            row = dict(i=i, j=j, removed=victim, noise=noise, hypotheses=weak["alternatives"],
                       original=rule, false=wrong["rule"], new_y=flipped["y"],
                       accepted=admitted["accepted"], error=admitted["error"],
                       composition_matches=admitted["judge"]["composition"])
            if i < 4:
                row["full"] = [rebuild(out / f"{i}-{j}-{tag}", spec, group, expected)
                               for tag, group, expected in (("lost", lacking, weak), ("clean", clean, frozen))]
                counts["store_pairs"] += 1
                if j == 0:
                    row["live"] = live(out / f"{i}-live", spec, records, victim, noise)
                    counts["live"] += 1
            emit(row)
        actual = [json.loads(b) for b in trial("I", i, "false.jsonl").splitlines()]
        prior = next(a["payload"] for a in actual if a["event"] == "no_extra")
        counts["logged_false_accepted_wrong"] += int(prior["error"] and prior["accepted"])
    return counts
