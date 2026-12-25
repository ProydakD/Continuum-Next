"""Запуск повторного локального run на свежей копии. Из исходных trials ничего не переносится."""
from pathlib import Path
import shutil
import subprocess
import sys

w = Path(sys.argv[1])
r = w/"review-v1"
for src,dest in [("seal1","seal1"),("private/final","vault"),
                 ("final/inputs","final/inputs"),("final/pilot","final/pilot")]:
    shutil.copytree(w/src,r/dest)
for name in ["prereg.json","assignments.json"]:
    shutil.copy2(w/"final"/name,r/"final"/name)
assert not (r/"final/trials").exists()
with (r/"run.stdout").open("wb") as out,(r/"run.stderr").open("wb") as err:
    result=subprocess.run([sys.executable,"-B","-X","utf8","-m","experiments.continuum3_v4",
                           "run","--root",str(r/"final"),"--vault",str(r/"vault"),"--jobs","6"],
                          cwd=r/"seal1",stdout=out,stderr=err)
(r/"run.exit").write_text(str(result.returncode))
sys.exit(result.returncode)
