"""Вход для ОПЕРАТОРА после закрытия. Нет CLI для чтения сдач, ключей, распределений или raw."""
from hashlib import sha256
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import run
import extra
import series
import explain

ENABLED={"activation","retained","rejection","scope"}


def manifest():
    files = ("mask.jsonl","registry.jsonl","additional.jsonl","inside.py","register.py","run.py",
             "audit.py","extra.py","report.py","secondary.py","series.py","RULES.md","receipts.jsonl",
             "explain.py","inside_explain.py","explain.sealed.json","variants.py")
    return dict(plan=a.PLAN, bridge=a.VERSION, seals=series.SEALS,
                files={x:a.sha((a.HERE/x).read_bytes()) for x in files})


def authorize(step, *, closed, report_sha, task_sha, judge_sha, visible_sha, snapshot_sha):
    if closed is not True:
        raise ValueError("Only after the primary series is closed")
    if type(step) is not int or not 1<=step<=200:
        raise ValueError("Not a primary step")
    raw=(a.HERE/"secondary.lock.json").read_bytes()
    if a.sha(raw)!=report_sha or a.encode(manifest())!=raw:
        raise ValueError("Wrong diagnostic binding")
    series.verify()
    card,_,_=a.check_binding(step)
    _, state=a.bridge._card(card["key"])
    if (task_sha,judge_sha,visible_sha,snapshot_sha)!=(card["task"],card["judge"],card["visible"],card["snapshot"]):
        raise ValueError("Wrong task, judge, visible or snapshot")
    if a.digest(state["files"])!=visible_sha:
        raise ValueError("Wrong source material")
    panels=[q for q in a.table(a.HERE/"mask.jsonl") if q["step"]==step]
    expected=["pairs"] if step in a.QUEUE else ["pairs","additional"]
    if [q["panel"] for q in panels]!=expected:
        raise ValueError("Wrong panel order")
    regs={q["step"]:q for q in a.table(a.HERE/"additional.jsonl")}
    for mask in panels:
        if mask["panel"]=="pairs":
            reg=run.REGISTRY[step-1]
            run.material(step)
        else:
            reg=regs[step]
            extra.material(reg)
        if mask["script"]!=reg["script"] or mask["suite"]!=reg["suite"]:
            raise ValueError("Unknown panel material")
    return panels,state,regs.get(step)


def classify(mask,observed):
    if observed is None or len(observed)!=len(mask["checks"]):
        return {"technical":True,"checks":[]}
    result=[]
    for c,actual in zip(mask["checks"],observed,strict=True):
        if c["use"] not in ENABLED:
            continue
        if actual in ("error","unexpected","empty","loss","unparsed"):
            state="technical"
        elif c["reference"]==actual:
            state="match"
        elif c["use"]=="scope":
            state="dialect_change"
        else:
            state="different"
        result.append(dict(index=c["index"], group=c["group"], use=c["use"], state=state,
                           exact_fix=c["reference"]=="fixed"))
    return {"technical":any(c["state"]=="technical" for c in result),"checks":result}


def check_step(step, replacements, *, edit_sha, closed, report_sha, task_sha, judge_sha, visible_sha, snapshot_sha):
    """Только доверенный локальный оператор: полные байты UTF-8 по путям bridge; все SHA извне."""
    panels,state,other=authorize(step,closed=closed,report_sha=report_sha,task_sha=task_sha,
                                 judge_sha=judge_sha,visible_sha=visible_sha,snapshot_sha=snapshot_sha)
    a.bridge._validate(state,replacements)
    edits=dict(replacements)
    if a.replacements(edits)!=edit_sha:
        raise ValueError("Edited files differ from original receipt")
    out=[]
    for panel in panels:
        def sample():
            if panel["panel"]=="pairs":
                return run.check(step,edits,edit_sha)
            return extra.check(other,edits,edit_sha)
        first,second=sample(),sample()
        stable=first["observed"] is not None and first["observed"]==second["observed"]
        verdict=classify(panel,first["observed"] if stable else None)
        out.append(dict(panel=panel["panel"],script=panel["script"],stable=stable,
                        evidence=[first["output_sha256"],second["output_sha256"]],**verdict))
    return dict(step=step,edit=edit_sha,judge=judge_sha,report_sha=report_sha,panels=out)


def check_focus(step, replacements, *, edit_sha, closed, report_sha, task_sha, judge_sha, visible_sha, snapshot_sha):
    """Отдельный исследовательский канал 6 позиций, без пересмотра основной или вторичной оценки."""
    _,state,_=authorize(step,closed=closed,report_sha=report_sha,task_sha=task_sha,
                         judge_sha=judge_sha,visible_sha=visible_sha,snapshot_sha=snapshot_sha)
    a.bridge._validate(state,replacements)
    edits=dict(replacements)
    if a.replacements(edits)!=edit_sha:
        raise ValueError("Different replacement bytes")
    frozen=json.loads((a.HERE/"explain.sealed.json").read_bytes())
    raw=(a.PRIVATE/"explain.jsonl").read_bytes()
    if a.sha(raw)!=frozen["inputs"]:
        raise ValueError("Unknown explanatory probe")
    probes=[row for row in map(json.loads,raw.splitlines()) if row["step"]==step]
    if len(probes)!=1:
        raise ValueError("No focus panel for this position")
    key,source=explain.script(probes[0])
    sig=a.sha(source.encode())
    if not any(row["step"]==step and row["judge"]==judge_sha and row["script"]==sig for row in frozen["items"]):
        raise ValueError("Unknown script")
    outputs=[]
    for _ in range(2):
        response=a.bridge.check(key,edits,source)
        lines=[s[7:] for s in response["output"].splitlines() if s.startswith("DETAIL:")]
        values=None
        if response["ok"] and len(lines)==1:
            try:
                labels=json.loads(lines[0])
                if (isinstance(labels,list) and len(labels)==len(probes[0]["checks"])
                    and all(isinstance(s,str) and s in explain.ALPHABET for s in labels)):
                    values=labels
            except (ValueError,RecursionError):
                pass
        outputs.append(values)
    stable=outputs[0] is not None and outputs[0]==outputs[1]
    return dict(step=step,edit=edit_sha,judge=judge_sha,report_sha=report_sha,script=sig,stable=stable,
                technical=not stable or any(x in ("error","invalid","unstable","loss") for x in outputs[0]),
                observed=outputs[0] if stable else None)


if __name__=="__main__":
    if sys.argv[1:]!=["--freeze"]:
        raise SystemExit("Only --freeze; operator supplies in-memory replacements via check_step")
    raw=a.encode(manifest())
    a.fixed(a.HERE/"secondary.lock.json",raw)
    print(sha256(raw).hexdigest())
