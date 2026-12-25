"""Сверка слепой оценки с проектными result.json, отдельно от повторного запуска."""
from collections import Counter
import math
from base import read, R, F, OUT, save, SIZE, file_sha

BLIND = "a44658e298cd13ad504893a0bec4bdc65ffc5f63f9fbbf07296e2e6913059c78"


def verify():
    assert file_sha(OUT/"blind.json")==BLIND
    primary = read(OUT/"blind.json")
    for path in [OUT/name if name.endswith(".py") else R/name for name in primary["sha256"]]:
        assert file_sha(path)==primary["sha256"][path.name],path.name


def reconcile():
    verify()
    global_counts = Counter()
    corrections = Counter()
    for d,n in SIZE.items():
        if d=="II":
            continue
        rows = read(R/(d+".json"))
        for i in range(n):
            doc = read(F/"trials"/d/str(i)/"result.json")
            branches = doc["branches"]
            assert set(rows[i])==set(branches)
            global_counts["projects"]+=1
            global_counts["branches"]+=len(branches)
            for arm, observed in rows[i].items():
                compared = observed.copy()
                reference = branches[arm].copy()
                if d=="I" and arm in ("IDEAL","NO_SEARCH"):
                    size = len(read(F/"inputs"/d/f"{i}.json")["episodes"])
                    corrections["I_full_stream_cost_minus_displayed_"+arm]+=size-observed["cost"]
                    compared["cost"]=size
                if d=="III":
                    corrections["III_ineligible_with_proposal_"+arm]+=compared["prevented"]
                    compared["first_hits"]=compared["first"]
                    compared["mandatory_stop"]-=compared["prevented"]
                if d=="IV":
                    reference.update(doc["details"][arm])
                if d=="V":
                    if arm=="META":
                        amount = len(read(F/"inputs"/d/f"{i}.json")["source"]["episodes"])
                        corrections["META_paid_source"]+=amount
                        for key in ("cost","primary_cost","source"):
                            compared[key]+=amount
                    compared["history_cost"]=compared["source"]
                    compared["informative"]=compared["probe_hits"]
                for key in reference.keys() & compared.keys():
                    a,b = reference[key],compared[key]
                    if isinstance(a,float):
                        assert math.isclose(a,b,abs_tol=1e-14)
                    else:
                        assert a==b,(d,i,arm,key,a,b)
                    global_counts["verified_fields"]+=1
            if d=="III":
                extra = doc["details"]
                costs = extra["costs"]
                assert costs["own"]==sum(v["cost"] for v in rows[i].values())
                for k,v in costs.items():
                    global_counts["III_"+k]+=v
                global_counts["III_training"]+=extra["training"]["cost"]
                for cut,snap in extra["snapshots"].items():
                    global_counts["prefix_"+cut]+=snap["prefix"]["cost"]
                    for arm,record in snap["fresh"].items():
                        global_counts["fresh_"+arm]+=record["cost"]
                for arm,cmp in extra["comparisons"].items():
                    global_counts["stable_last32_"+arm]+=int(cmp["last32"])
                    for cut in (32,64,128,256,512):
                        global_counts[f"repaid_{arm}_{cut}"]+=int((cmp["sustained"] or 513)<=cut)
    matched = read(R/"trajectory-check.json")
    for key in global_counts.keys() & matched.keys():
        assert global_counts[key]==matched[key],key
    for a,b in (("shared","prefix_once"),("fresh","fresh_all"),("starts","transfer_fresh"),("training","source_416")):
        assert global_counts["III_"+a]==matched[b]
    assert global_counts["projects"]==856
    return dict(blind_sha256=BLIND,observations=global_counts,adjustments=corrections,
                discrepancies_after_alignment=0)


if __name__=="__main__":
    save(OUT/"alignment.json",reconcile())
