"""Сверка переходов вне подтверждающей выборки. Только локальные следы."""
from collections import Counter
import json

from base import read, save, W, R, fingerprint, sha


def inspect(mode):
    base = W/"journey"/mode
    control = W/"journey"/(mode+"-control")
    steps = ["A","B","C","II","early","resume","IV","V"]
    snapshots = {tag:read(base/(tag+".json")) for tag in steps}
    previous = None
    results = {}
    for tag in steps:
        event = snapshots[tag]
        assert event["mode"]==mode and event["action"]==tag
        results[tag] = event["result"]
        if previous:
            for field in ("cursor","digest"):
                assert previous[field]==event["before"][field]
        previous = event["after"]
        if mode=="FULL":
            seq = 0
            for page in previous["page_log"]:
                assert page["after_seq"]==seq and page["at_seq"]==(previous["cursor"] if seq else None)
                assert page["cursor"]==previous["cursor"]
                seq = page["next_seq"]
                assert page["has_more"]==(seq<previous["cursor"])
            assert seq==previous["cursor"]
    for tag in "ABC":
        obs = results[tag]["observation"]
        a,b,c = obs["x"]
        assert a+max(b,c)==obs["y"] and results[tag]["cost"]==1
    assert results["C"]["decision"]["rule"]==("110" if mode!="GUARD" else None)
    paths = ["steps-0-64.jsonl","steps-64-128.jsonl"]
    raw = b"".join((base/tag).read_bytes() for tag in paths)
    assert raw==(control/"steps-0-128.jsonl").read_bytes()
    costs = []
    solved = 0
    for i,row in enumerate(map(json.loads,raw.splitlines()),1):
        assert row["step"]==i and row["branch"]==mode
        assert fingerprint(row["proposal"])==row["commitment"]
        assert fingerprint(row["input"])==row["input_hash"]
        checks = row["checks"]
        assert all(q["allowed"] and q["cost"]==1 for q in checks)
        costs.append(len(checks)+row["permissions"]["recovery"])
        if row["executed"]:
            assert row["permissions"]["action"] and row["evidence"]==checks[-1]["observation"]
            q = row["input"]["task"]
            a,b,c = q["values"]
            rate = row["evidence"]["value"]
            assert rate>0 and q["family"]=="plain"
            expected = (a+b)*rate+c if q["domain"]=="tariff" else max(0,c*rate-a-b)
            assert row["action"]==expected
            solved+=1
    assert len(costs)==128
    continuous = read(control/"continuous.json")
    assert continuous["after"]["digest"]==snapshots["resume"]["after"]["digest"]
    assert results["resume"]["late"]==continuous["result"]["late"]
    for tag, outcome in [("first",results["II"]),("late",results["resume"]["late"])]:
        initial = read(base/(tag+"-commit.json"))
        assert initial["input_hash"]==fingerprint(initial["input"])
        assert initial["proposal"]==outcome["proof"]["probe"] and outcome["cost"]==1
        assert outcome["program_control"] and outcome["actual_model_calls"]==0
    assert results["early"]["cost"]==sum(costs[:64])
    assert results["resume"]["cost"]==sum(costs[64:])+1
    assert sum(costs)+1==continuous["result"]["cost"]
    recovery = read(base/"recovery-request.json")
    adapt = results["IV"]
    assert adapt["cost"]==recovery["price"]+sum(x["cost"] for x in adapt["auction"])
    assert adapt["ranks"]==[0,1] and adapt["prices"]==[[1,4],[4,1]]
    for offer in adapt["auction"]:
        assert offer["display_blocked"] and offer["price"]==offer["observation"]["value"]
        assert offer["observation"]["cut"]==offer["required"] and offer["observation"]["certified"]
    if mode!="GUARD":
        assert adapt["restored"]["support"]==["fee:0","fee:fresh","fee:2"] and adapt["blocked"]["rule"] is None
    if mode=="FULL":
        assert len(adapt["removed"])==3 and adapt["old_derivative"] is None
    transfer = results["V"]
    assert transfer["cost"]==sum(x["cost"] for x in transfer["packing"]+transfer["warehouse"])
    assert [v["action"] for v in transfer["packing"]]==["approve","hold"]
    assert [v["action"] for v in transfer["warehouse"]]==["accept","reject","stop"]
    for job in transfer["warehouse"]:
        b = job["basis"]
        if job["observation"]["certified"]:
            assert job["available"]==min(b["A"]["value"]//2,b["B"]["value"])-b["reservations"]["value"]
        else:
            assert not job["executed"] and len(job["witnesses"])==2
    return dict(cost=sum(v["cost"] for v in results.values()), steps_III=sum(costs), solved_III=solved,
                cursor=previous["cursor"], steps_sha256=sha(raw), first=results["II"]["choice"])


if __name__=="__main__":
    save(R/"chain-check.json",{k:inspect(k) for k in ("GUARD","INDEX","FULL")})
