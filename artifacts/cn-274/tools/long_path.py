"""Запуск собранной версии через полноценную CLI и Python на пути длиннее MAX_PATH."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    home=Path(sys.argv[1]).resolve(strict=True)
    env=Path(sys.argv[2]).resolve(strict=True)
    python=env/"Scripts/python.exe"
    cli=env/"Scripts/continuum-next.exe"
    with tempfile.TemporaryDirectory(dir=home) as work:
        root=Path(work)/("Длинное имя профиля "*5+"01")/("Большой каталог "*6+"02")/("Папка "*8+"03")
        root.mkdir(parents=True)
        path=root/"изолированная база.db"
        assert len(str(path))>300
        program="""from continuum_next import Store,__version__
import continuum_next as cn
import sys,json
s=Store(sys.argv[1],actor='test')
r=s.create_task('case','verify','run',version='v1')
print(json.dumps([__version__,cn.__file__,r['id'],s.recommend(r['id'],version='v1',conditions='lab',objective='note_rank')]))
"""
        def run(*cmd):
            p=subprocess.run(cmd,cwd=home,capture_output=True,timeout=60)
            print(json.dumps(dict(command=[str(x) for x in cmd],stdout=p.stdout.decode(),stderr=p.stderr.decode(),
                                  exit=p.returncode),ensure_ascii=False))
            if p.returncode:
                raise RuntimeError("child exit")
            return json.loads(p.stdout)
        version,package,task,expected=run(python,"-I","-B","-X","utf8","-c",program,path)
        assert version=="2.7.4" and Path(package).resolve().is_relative_to(env)
        raw=run(cli,"--db",path,"--actor","test","--json","recommend",task,
                "--version","v1","--conditions","lab","--objective","note_rank")
        assert raw==expected
        print("OK",version,len(str(path)),"characters",path.stat().st_size,"bytes; CLI == Store")


if __name__=="__main__":
    main()
