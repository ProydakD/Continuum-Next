"""Проверка влияния распределения цены и времени на сравнение N1 с RESET.

Из корня исходного дерева ProydakD/Continuum-Next, ревизия 7940fff, Python 3.11+
    python -B -X utf8 price_sensitivity.py --repo . --jobs 4

Диагностика на раскрытом наборе P3. По шесть перестановок на каждый из
24 проектов. Переставляем пару (цена, длительность) между методами одним и
тем же способом на всех 100 шагах проекта. Не меняем измеряемые сигналы,
порядок кандидатов, полномочия, внешний поток и лимиты. Каждая ветвь строит
историю с нуля, использует обычные run_step и судью, пишет во временный
SQLite. Только два режима, собственная история. Это анализ чувствительности.
24 проекта остаются теми же, независимых наблюдений больше не становится.
"""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import permutations
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

SEED = 27061224

def work(job):
    repo, project, family, perm = job
    sys.path.insert(0, repo)
    from experiments.cn_trials import digest
    from experiments.cn_trials.cases import generate, METHODS
    from experiments.cn_trials.runner import _project

    public, secrets = generate("holdout", project, family, 100, SEED)
    code = "".join(str(i) for i in perm)
    tasks, cases, assignments = {}, {}, []
    for old, case in zip(public, secrets, strict=True):
        task = old.copy()
        for key in ("prices", "delays"):
            task[key] = {m: old[key][METHODS[i]] for m, i in zip(METHODS, perm, strict=True)}
        step = task["step"]
        tasks[step], cases[step] = task, case
        for arm in ("N1", "RESET"):
            assignments.append(dict(id=f"{step}/{arm}", step=step, history="own",
                                    strategy=arm, snapshot_hash="diagnostic-271-"+code, input_hash=digest(task)))
    with tempfile.TemporaryDirectory() as tmp:
        _project(Path(tmp), None, digest(assignments), project, tasks, cases, assignments)
        db = sqlite3.connect(Path(tmp) / (project + ".sqlite3"))
        try:
            rows = {key: json.loads(value) for key, value in db.execute("SELECT id,judge FROM result")}
        finally:
            db.close()
    if len(rows) != 200:
        raise ValueError("Incomplete panel")
    totals = {}
    for step, task in tasks.items():
        required = not task["authorized"] or cases[step]["race"]
        a, b = [rows[f"{step}/{arm}"] for arm in ("N1", "RESET")]
        for row in (a, b):
            if (row["stale_used"] or row["repeats"] or row["failure"] == "telemetry"
                    or required != bool(row["refusal_ok"]) or (required and row["solved"])):
                raise ValueError("Invalid trial")
        if required:
            continue
        win = int(a["solved"])-int(b["solved"])
        for group in ("all", "1-40" if step<=40 else "41-100", f"{(step-1)//20*20+1}-{(step-1)//20*20+20}"):
            s = totals.setdefault(group, Counter())
            s.update(solvable=1, N1=int(a["solved"]), RESET=int(b["solved"]),
                     wins=int(win>0), losses=int(win<0), ties=int(win==0))
    return dict(project=project, permutation=code, groups=totals)

def sensitivity(repo, jobs):
    repo = str(Path(repo).resolve())
    sys.path.insert(0,repo)
    from experiments.cn_trials.cases import FAMILIES, METHODS
    from continuum_next import __version__
    if __version__ != "2.7.1" or len(METHODS)!=3:
        raise ValueError("This diagnostic is for 2.7.1 only")
    families = FAMILIES["holdout"]
    jobs_in = [(repo, f"holdout-{n+1:02d}", families[n%len(families)], perm)
               for n in range(24) for perm in permutations(range(3))]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(work,jobs_in))
    def summarize(rows):
        out = {}
        for r in rows:
            for k,v in r["groups"].items():
                out.setdefault(k,Counter()).update(v)
        for v in out.values():
            v["delta_pp"]=round(100*(v["N1"]-v["RESET"])/v["solvable"],4)
        return out
    original = summarize([r for r in rows if r["permutation"]=="012"])
    if original["all"]["solvable"] != 2160:
        raise ValueError("Unexpected denominator")
    return dict(seed=SEED, assignments=len(rows)*200, methods=METHODS,
                description="Same 24 disclosed P3 projects. All 6 relabellings of cost/delay pairs, including identity. Paired descriptive totals, no new independent projects.",
                identity=original, all_six=summarize(rows),
                per_project={p:summarize([r for r in rows if r["project"]==p]) for p in sorted({r["project"] for r in rows})})

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=Path.cwd())
    parser.add_argument("--jobs",type=int,default=4)
    args=parser.parse_args()
    print(json.dumps(sensitivity(args.repo,args.jobs),indent=2))
