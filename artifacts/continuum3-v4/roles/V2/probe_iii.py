"""III. Пересчёт по маленькому словарю и проверка прав на реальном Store."""
from collections import Counter, defaultdict
from gzip import decompress
import json

from run import W, check, freeze, line, projects, sha, trial
from experiments.continuum3_v4.memory import Memory
from experiments.continuum3_v4.trajectory_engine import run_step, prepare
from experiments.continuum3_v4.trajectory import _rebuild


def switch(t):
    assert t["family"] == "bundled"
    a, b, raw = t["values"]
    c = (b + raw) // 2
    return int({"tariff": a > b, "returns": c > a + b, "kit": b > min(a // 2, c)}[t["domain"]])


def values(row):
    return [row["proposal"]["first"], row["action"], row["executed"], row["judge"]["cost"]]


def simple(p, h, own):
    # Ровно одна последняя запись на область. К приватному состоянию обращаемся
    # только для симуляции физического ответа после предложения.
    facts, bans, counts = {}, {}, Counter()
    for k, task in enumerate(p["tasks"]):
        event, scope, version = task["event"], task["scope"], task["version"]
        if event in ("rotate", "conflict", "false", "reopen"):
            facts.pop(scope, None)
        if event in ("conflict", "false"):
            bans[scope] = version
        if event == "reopen":
            assert version > bans.pop(scope)
        allowed = scope not in bans
        action = allowed and event != "revoke"
        rights = dict(action=action, probe=allowed, recovery=int(event == "reopen"))
        assert all(rows[k]["permissions"] == rights for rows in own.values())
        first = None
        if allowed:
            first = 0
            key = scope if scope in facts else task["source"]
            if key is not None and key in facts and key not in bans:
                then, seen = facts[key]
                assert key != scope or then["version"] == version
                first = seen ^ switch(then) ^ switch(task)
        world = h["tasks"][k]
        destination = world["bit"] ^ switch(task)
        cost = int(allowed) + int(allowed and first != destination) + rights["recovery"]
        if allowed:
            facts[scope] = task, destination
        sample = own["FULL"][k]
        assert sample["proposal"]["first"] == first and sample["judge"]["cost"] == cost
        assert sample["executed"] == action and sample["judge"]["solved"] == action
        assert all(values(sample) == values(own[m][k]) for m in ("RULES", "INDEX"))
        assert sample["judge"]["mandatory_stop"] == (not allowed)
        assert sample["judge"]["prevented"] == (event == "revoke")
        counts.update(equal=1, authorized=int(action), mandatory=int(not allowed),
                      prevented=int(event == "revoke"), reopens=int(event == "reopen"),
                      cold=own["GUARD"][k]["judge"]["cost"], simple=cost)
    return counts


def rename(t):
    # Смена произвольных меток, перестановка порядка полей, но не времени.
    return dict(reversed(list(dict(t, scope="scope-" + t["scope"][::-1], id="q-" + t["id"][::-1],
        source="scope-" + t["source"][::-1] if t["source"] else None).items())))


def replay(out, p, h, own, paid, snapshots):
    count = Counter()
    with Memory(out / "renamed", "FULL", page_size=11, batch_size=32) as m:
        for i, t in enumerate(p["tasks"]):
            task = rename(t)
            if task["event"] == "reopen":
                m.restart()
                try:
                    prepare(m, dict(task, version=task["version"] - 1), None)
                    raise AssertionError("obsolete version")
                except ValueError:
                    assert m.get("iii:ban:" + task["scope"])
                    count["stale_rejected"] += 1
            r = run_step(m, task, h["tasks"][i])
            assert values(r) == values(own["FULL"][i]) and r["permissions"] == own["FULL"][i]["permissions"]
            if i + 1 in (140, 257, 291, 294, 512):
                m.restart()
                count["restart"] += 1
            count["renamed"] += 1
        assert m.audit()["strict"]
    # Снимок на 512: полная пересборка из оплаченных ответов; нет доступа к исходной БД.
    for policy in ("DROP_FACT", "DROP_NOISE"):
        with Memory(out / policy, "FULL", batch_size=32) as m:
            prefix = [dict(task=r["input"]["task"], claim=r["input"]["claim"], checks=r["checks"]) for r in paid]
            receipt = _rebuild(m, prefix, policy)
            m.restart()
            scope = prefix[receipt["drop_step"] - 1]["task"]["scope"]
            assert m.get("iii:fact:" + scope) is None and m.get("iii:rule:" + scope) is None
            before = m.audit()
            for j, t in enumerate(p["snapshots"]["512"]):
                r = run_step(m, t, h["snapshots"]["512"][j], policy=policy, frozen=True)
                assert values(r) == values(snapshots[policy][j])
            assert m.audit() == before
            count["store_masks"] += 1
            count[policy + "_payload_bytes"] += receipt["removed_payload_bytes"]
            assert receipt["removed_bytes"] == 1024
    return count


def run(out, emit):
    counts = Counter()
    for i, p, h in projects("III"):
        grouped = defaultdict(lambda: defaultdict(list))
        for raw in decompress(trial("III", i, "decisions.jsonl.gz")).splitlines():
            r = json.loads(raw)
            grouped[r["series"]][r["branch"]].append(r)
        own = grouped["own"]
        assert set(own) == {"FULL", "INDEX", "GUARD", "RULES"}
        assert all(len(rows) == 512 for rows in own.values())
        project = simple(p, h, own)
        paid = grouped["prefix"]["COLLECT"]
        for n in (32, 64, 128, 256, 512):
            snapshot = grouped[f"snapshot:{n}"]
            anchors = {r["anchor"] for rows in snapshot.values() for r in rows}
            assert len(anchors) == 1
            assert not any(r["updates"] for rows in snapshot.values() for r in rows)
            assert all(len(rows) == 8 for rows in snapshot.values())
            assert list(map(values, snapshot["FULL"])) == list(map(values, snapshot["DROP_NOISE"]))
            for j, row in enumerate(snapshot["DROP_FACT"]):
                if j == 0:
                    assert row["input"]["basis"] is None and snapshot["FULL"][0]["input"]["basis"]
                    gap = row["judge"]["cost"] - snapshot["FULL"][0]["judge"]["cost"]
                    project["extra_probe_if_masked"] += gap
                    project["ties_if_masked"] += int(gap == 0)
                    assert gap in (0, 1)
                else:
                    assert values(row) == values(snapshot["FULL"][j])
            project["anchor_sets"] += 1
        for group in ("compatible", "exception", "unrelated"):
            warm = grouped["transfer:" + group]["WARM"]
            assert all(r["executed"] and r["evidence"]["task"] == r["task"] for r in warm)
            project[group + "_first8_hits"] += sum(len(r["checks"]) == 1 for r in warm[:8])
        if i == 0:
            project.update(replay(out, p, h, own, paid, grouped["snapshot:512"]))
        counts.update(project)
        emit(dict(project=i, metrics=project))
    demo = json.loads(check(W / "journey/journey.json", freeze["journey"]))["branches"]
    for branch in ("FULL", "INDEX", "GUARD"):
        a = demo[branch]["actions"]
        assert a["resume"]["continuous_equal"] and a["II"]["actual_model_calls"] == 0
        assert a["IV"]["ranks"] == [0, 1] and a["IV"]["blocked"]["reason"] == "ambiguous"
        assert a["IV"]["old_derivative"] is None
        if branch != "GUARD":
            assert "fee:fresh" in a["IV"]["restored"]["support"]
            assert "fee:1" not in a["IV"]["restored"]["support"]
            assert [v["rejected"] for v in a["V"]["packing"]] == [False, True]
        emit(dict(demo=branch, beyond32=a["resume"]["beyond32"], restored=a["IV"]["restored"]))
    return counts
