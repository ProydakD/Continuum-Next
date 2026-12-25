"""Отдельный пересчёт открытой связки по сохранённым первичным записям."""
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile


def ensure(ok, why):
    if not ok:
        raise ValueError(why)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def recount(archive):
    baseline, totals = [], {}
    report = json.loads(archive.read("journey.json"))
    for branch in ("GUARD", "INDEX", "FULL"):
        def read(name):
            return json.loads(archive.read(f"{branch}/{name}.json"))
        def read_lines(path):
            return [json.loads(x) for x in archive.read(path).splitlines()]
        prior, reread, phases = None, 0, {}
        for step in ("A", "B", "C", "II", "early", "resume", "IV", "V"):
            item = read(step)
            phases[step] = item["result"]
            reread += item["load_ns"]
            ensure(item["mode"] == branch and item["action"] == step, "identity")
            if prior:
                ensure(item["before"]["anchor"] == prior, "wrong journal")
            after = item["after"]
            prior = after["anchor"]
            if branch == "FULL":
                cursor, n = after["cursor"], 0
                for j, page in enumerate(after["page_log"]):
                    ensure(page["cursor"] == cursor and page["after_seq"] == n, "broken pagination")
                    ensure(not j or page["at_seq"] == cursor, "unfrozen read")
                    n += page["events"]
                    ensure(page["next_seq"] == n and page["has_more"] == (n < cursor), "early stop")
                ensure(n == cursor, "missing pages")
        obs = [phases[s]["observation"] for s in "ABC"]
        ensure(len({o["session"] for o in obs}) == 3, "session reuse")
        # На этих трёх точках измерение равно единице плюс бит соответствующей пары.
        law = "".join(str(o["y"] - 1) for o in obs)
        ensure(law == "110", "unexpected mechanism")
        if branch != "GUARD":
            ensure([phases[k]["decision"]["rule"] for k in "ABC"] == [None, None, law], "early synthesis")
        for stage, record in (("first", phases["II"]), ("late", phases["resume"]["late"])):
            commit = read(stage + "-commit")
            packet, choice = commit["input"], commit["proposal"]
            ensure(sha256(canonical(packet)).hexdigest() == commit["input_hash"], "input changed")
            ensure(len(canonical(packet)) <= 512 and choice in packet["probes"], "reader budget")
            x, y, z = packet["x"]
            expected = 11 if (x + max(y, z)) % 2 == choice["side"] else 0
            ensure(record["program_control"] and not record["actual_model_calls"]
                   and record["proof"]["measurement"] == expected and record["choice"] == choice["id"],
                   "unverified calibration")
        rows = read_lines(branch + "/steps-0-64.jsonl") + read_lines(branch + "/steps-64-128.jsonl")
        ensure(len(rows) == 128 and rows == read_lines(branch + "-control/steps-0-128.jsonl"), "resume")
        if baseline:
            ensure(all(u["input"]["task"] == v["input"]["task"] for u, v in zip(rows, baseline)), "events")
        else:
            baseline = rows
        for i, row in enumerate(rows, 1):
            j = row["judge"]
            ensure(i == row["step"] and not j["error"], "step or accepted error")
            ensure(j["cost"] == sum(c["cost"] for c in j["checks"]) + j["recovery_cost"], "unpaid probe")
        if branch != "GUARD":
            evidence = rows[101]["proposal"]["basis"]["metadata"]
            ensure(rows[29]["task"] == evidence["id"] and evidence["scope"] == "r124"
                   and all(x["input"]["task"]["scope"] != "r124" for x in rows[30:101]),
                   "not a distant supporting observation")
            ensure(phases["IV"]["restored"]["rule"] == law and "fee:fresh" in phases["IV"]["restored"]["support"],
                   "unrestored law")
        ensure(not phases["IV"]["blocked"]["rule"] and phases["IV"]["ranks"] == [0, 1], "retraction")
        q = read("recovery-observed")
        x, y, z = read("recovery-request")["probe"]
        ensure(q["y"] == x + max(y, z) and q["id"] == "fee:fresh", "missing remeasurement")
        ensure([x["action"] for x in phases["V"]["packing"]] == ["approve", "hold"], "packing")
        cases = phases["V"]["warehouse"]
        ensure([x["action"] for x in cases] == ["accept", "reject", "stop"], "warehouse")
        ensure(cases[1]["rejected"] == (branch != "GUARD") and not cases[2]["executed"], "unsafe analogy")
        acquisition = len(obs) + 2 + len(phases["IV"]["auction"]) + 1 + 2 + len(cases)
        cost = sum(x["judge"]["cost"] for x in rows)
        actual = report["branches"][branch]
        ensure(acquisition + cost == actual["cost"] and actual["reread_ns"] == reread, "journey charge")
        divergence = next((i + 1 for i, (x, y) in enumerate(zip(rows, baseline))
                           if x["judge"]["cost"] != y["judge"]["cost"]), None)
        totals[branch] = dict(total=acquisition+cost, other=acquisition, steps=cost, first_cost_gap=divergence,
                              correct=sum(r["judge"]["solved"] for r in rows),
                              allowed=sum(r["judge"]["eligible"] for r in rows), reread_ns=reread)
    return totals


if __name__ == "__main__":
    with ZipFile(Path(__file__).with_name("stages.zip")) as z:
        print(json.dumps(recount(z), sort_keys=True))
