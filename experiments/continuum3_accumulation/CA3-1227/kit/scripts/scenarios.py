"""Known-answer cases for the calculator only."""
from collections import Counter
import json
from analyze import analyze
from study import check, digest, K
from simulate import generate


def run():
    report = {"scope":"synthetic calculator tests only", "research_result":False, "cases":{}}
    for mode, expected in (("equal",(0,0,0,0)),("recent",(25,0,0,0)),("growth",(37.5,37.5,25,12.5))):
        d,c,p,r=generate(5,mode)
        result=analyze(d,p,r)
        last=result["aggregate"][200]
        outcome=(last["probe"]["D0"]["delta_pp"]["mean"],last["probe"]["D10"]["delta_pp"]["mean"],
                 result["history_growth_200_minus_50_pp"]["mean"],last["prefix"]["B"]["delta_pp"]["mean"])
        check(outcome==expected, mode + ": unexpected contrasts")
        check(result["main"]["n"]==4000 and result["diagnostics"]["n"]==1400, "selection")
        check(result["descriptive_only"] and "NOT_FIELD_DATA" in result["flags"],"stage")
        report["cases"][mode]=dict(synthetic_projects=5,rows=len(r),
            roles=Counter(x["role"] for x in p),checkpoints=list(K),schedule_hash=digest(p),
            D_vs_D0_final_pp=outcome[0],D_vs_D10_final_pp=outcome[1],
            history_growth_pp=outcome[2],D_vs_B_main_pp=outcome[3],status="PASS")
    return report


if __name__=="__main__":
    print(json.dumps(run(),sort_keys=True,indent=2))
