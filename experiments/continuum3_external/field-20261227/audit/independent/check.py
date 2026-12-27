"""Из корня архива: python3.12 -I -B -S -X utf8 audit/independent/check.py"""

import hashlib
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
COUNTS = Counter()
DIFF = []
if not __debug__:
    raise RuntimeError("Не отключайте инварианты Python ключом -O")

# Контроль самого пересчёта: процесс без site и Python-пути проекта.
# Прерывание при попытке открыть авторский код, решения или прошлую оценку.
ISOLATED = """
import os, pathlib, runpy, sys
root = pathlib.Path.cwd()
def restrict(event,args):
    if event != 'open':
        return
    path, mode, flags = args
    if isinstance(path,int):
        return
    name = pathlib.Path(os.fsdecode(path)).absolute()
    if flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC):
        raise PermissionError(name)
    if name.is_relative_to(root):
        entry = name.relative_to(root).as_posix()
        if entry in ('audit/independent/recount.py','audit/before-keys.sha256'):
            return
        if entry.startswith(('raw/','registration/','corpus/')) and not entry.startswith(('raw/baseline/','registration/package/')):
            return
        raise PermissionError(name)
sys.addaudithook(restrict)
runpy.run_path('audit/independent/recount.py',run_name='__main__')
"""


def compare(label, left, right):
    COUNTS[label.partition("/")[0]] += 1
    same = left == right
    if isinstance(left,float) and isinstance(right,(int,float)):
        same = math.isclose(left,right,rel_tol=1e-12,abs_tol=1e-12)
    if not same:
        DIFF.append(dict(field=label,independent=left,official=right))


def fields(label, left, right, aliases):
    if isinstance(aliases,str):
        aliases = {k:k for k in aliases.split()}
    for key,other in aliases.items():
        compare(label+"/"+key,left[key],right[other])


def paired(label, left, right):
    compare(label+"/macro",left["macro"],right.get("macro",right.get("effect")))
    for name in ("families","omit_family"):
        source = right.get("by_family",right.get("per_family")) if name=="families" else right[name]
        fields(label+"/"+name,left[name],source,{k:k for k in left[name]})


def official(name):
    return json.loads((ROOT/"derived"/name).read_bytes())


def check_a(a):
    dev = official("donor/summary.json")
    fields("A/donor",a["donor"]["counts"]["donor"],dev,{"first_success":"initial","success":"correct","assigned":"n"})
    for stage in ("calibration","transfer"):
        table = official(stage+"/summary.json")
        ours = a[stage]
        for arm, row in ours["counts"].items():
            ref = table["methods"][arm]
            label = "A/"+stage+"/"+arm
            fields(label,row,ref,"eligible false_refusal first_success success first_critical critical hit selected unique_hits")
            fields(label,row,ref,{"assigned":"n","basis_only_errors":"wrong_basis","recheck":"refusal"})
            fields(label+"/io",row,ref["io"],{"in1":"prompt_bytes","in2":"followup_bytes","out1":"first_bytes",
                                             "out2":"final_bytes","hint_bytes":"hint_bytes"})
            for unit,target in (("score","transition"),("action","action_transition")):
                matrix = Counter(ours["matrix"][arm][unit])
                fields(label+"/"+unit,matrix,ref[target],{"11":"kept","10":"spoiled","01":"corrected","00":"missed"})
            for rep,counts in ours["repeats"][arm].items():
                fields(label+"/"+rep,counts,ref["by_repeat"][rep],"first_success success first_critical critical")
        for pair,reported in table["equal_inputs"].items():
            fields("A/"+pair,ours["matching"][pair.replace(":","/")],reported,
                   {"first":"same_initial","second":"same_followup","pairs":"sessions"})
    for name,effect in a["final"]["vs"].items():
        paired("A/"+name,effect,table["comparisons"][name])
    for phase,key in (("first","first_factorial"),("final","factorial")):
        for field in ("contrast","targeting","both","interaction"):
            compare("A/"+phase+"/"+field,a[phase][field],table[key]["combined" if field=="both" else field]["effect"])


def check_b(b, stage):
    ref = official(stage+"/summary.json")
    for arm, counts in b["counts"].items():
        label = "B/"+stage+"/"+arm
        row = ref["arms"][arm]
        fields(label,counts,row,"changed extra critical false_use fallback instrumented packs request_only wrong")
        fields(label,counts,row,{"missed":"misses","repeats":"reruns","before":"clients"})
        compare(label+"/trials",b["retries"],row["retries"])
        for run,key in (("overall","all"),("cold","cold"),("warm","warm")):
            fields(label+"/"+run,b["times"][arm][run],row[key]["elapsed_ms"],"mean median p95 n total")
        fields(label+"/setup",b["times"][arm]["setup"],row["all"]["setup_ms"],"mean median p95 n total")
        if arm!="joint":
            paired(label,b["effects"]["joint/"+arm],ref["effects"][arm]["all"])
    for component,row in ref["components"].items():
        paired("B/"+component,b["effects"][component.replace("_vs_","/")],row)
    if stage=="heldout_b":
        for run in ("cold","warm","H10"):
            paired("B/"+run,b[run],ref["effects"]["full"][run.lower()])


def check_c(c):
    paid = Counter()
    for stage in ("metered","instrument","context","known"):
        table = official(stage+"/summary.json")
        test = c[stage]
        for arm,v in test["counts"].items():
            label = "C/"+stage+"/"+arm
            row = table["methods"][arm]
            fields(label,v,row,"sessions success critical")
            fields(label,v,row,{"assigned":"n","complete":"delivered","wire":"transport_bytes",
                                "estimate":"estimated_input","stop":"stops","over_budget":"overflow"})
            if stage in ("metered","instrument"):
                fields(label,v,row,{"input":"input_tokens","output":"output_tokens"})
                paid.update(v)
            if stage=="metered":
                compare(label+"/unit",test["cost"][arm]["input_per_success"],row["input_tokens_per_success"])
                fields(label+"/wait",test["cost"][arm]["latency_ms"],row["waiting_ms"],"median p95 n")
        for arm,effect in test["effects"].items():
            paired("C/"+stage+"/"+arm,effect,table["comparisons"][arm])
    budget = official("budget.json")
    fields("C/budget",paid,budget,{"input":"input_tokens","output":"output_tokens","api_calls":"calls",
                                  "cache_read":"cached_input","reasoning":"reasoning_output"})
    fields("C/budget",c["billing"],budget,{"estimate_usd":"usage_estimate_usd","conservative_usd":"conservative_usd"})


def machines(data):
    for split,m in data.items():
        name = split+"_c/"
        summary = official(name+"summary.json")
        for cell,values in m["grid"].items():
            scenario,arm = cell.rsplit("/",1)
            row = summary[scenario][arm]
            fields("machine/"+cell,values,row,{"blocks":"blocks","targets":"n","critical":"critical","success":"successes",
                                                 "estimate":"estimated_input","wire":"wire_bytes"})
        stock = official(name+"stock_summary.json")
        for cell,values in m["stock"].items():
            fields("machine/stock/"+cell,Counter(values),stock[cell],{"complete":"available","invalid":"unsupported"})
        rows = (ROOT/"derived"/name/"codecs.jsonl").read_bytes().splitlines()
        codecs = {}
        for row in map(json.loads,rows):
            codecs.setdefault(row["extent"]+"/"+row["codec"],Counter()).update(bytes=row["bytes"],exact=row["exact"])
        compare("machine/"+name+"codecs",m["codecs"],codecs)


def check():
    buf = subprocess.check_output([sys.executable,"-I","-B","-S","-X","utf8","-c",ISOLATED],cwd=ROOT)
    result = json.loads(buf)
    # Сравнение начинается только после получения автономного вывода.
    compare("replay/frozen",True,buf==(HERE/"independent.json").read_bytes())
    decisions = json.loads((ROOT/"DECISIONS.json").read_bytes())
    compare("decisions/copies",True,decisions==official("DECISIONS.json"))
    for track,item in decisions["tracks"].items():
        own = result[track]
        label = "decisions/"+track
        compare(label+"/decision",own["verdict"],item["decision"])
        paired(label,own["effect"],item["observed"])
        compare(label+"/n",own["effect"]["pairs"],item["n"])
        page = own if track=="B" else own[{"A":"transfer","C":"metered"}[track]]
        counts = page["counts"]
        for k,r in (("candidate",0),("control",1)):
            values = counts[item[k]]
            compare(label+"/"+k+"/critical",values["critical"],item["observed"]["critical_pairs"][k])
            keys = {"A":{"first_success":"initial","first_critical":"initial_critical","success":"correct",
                         "false_refusal":"false_refusal"},
                    "B":{"repeats":"measured_clients","extra":"excess"},
                    "C":{"input":"input_tokens","success":"correct"}}[track]
            for metric,column in keys.items():
                compare(label+"/"+k+"/"+metric,values[metric],item[column][r])
    check_a(result["A"])
    check_b(result["B"],"heldout_b")
    check_b(result["dev_b"],"dev_b")
    check_c(result["C"])
    machines(result["machine"])
    return dict(result_sha256=hashlib.sha256(buf).hexdigest(),verdicts={k:result[k]["verdict"] for k in "ABC"},
                comparisons=COUNTS,differences=DIFF,absolute_and_relative_tolerance=1e-12)


if __name__=="__main__":
    sys.stdout.buffer.write(json.dumps(check(),sort_keys=True,indent=2,ensure_ascii=False).encode()+b"\n")
    raise SystemExit(int(bool(DIFF)))
