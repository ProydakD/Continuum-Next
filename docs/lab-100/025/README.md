# 025 · Восстановление двух областей и проверка якорей

Есть проверка одного исторического файла. Можно расширить нагрузочное тестирование или провести репетицию восстановления из копии с независимыми якорями и перестроением индекса. Выбрана репетиция: она проверит совместимость изменений и даст владельцу конкретный порядок действий.

Проверка CLI через `python -` из worktree:

```python
from pathlib import Path
import subprocess,sys,json,tempfile
from continuum_next import Store
with tempfile.TemporaryDirectory() as d:
 db,copy,restored=[Path(d)/n for n in ('live.db','copy.db','restored.db')]
 def run(path,*args):
    cmd=[sys.executable,'-m','continuum_next','--json','--db',str(path),*map(str,args)]
    r=subprocess.run(cmd,capture_output=True,encoding='utf8',timeout=30)
    assert r.returncode==0,(r.stderr,r.stdout)
    return json.loads(r.stdout)
 a=Store(db)
 anchors={}
 for ws in ('lab','other'):
    a.create_task("a","b","c",ws)
    anchors[ws]=run(db,"--workspace",ws,"audit")["anchor"]
 run(db,"backup",copy)
 a.create_task("later","b","c")
 print("different",a.audit()["anchor"]!=anchors["lab"])
 print("verified",len(run(copy,"upgrade",restored)["verified"]))
 for ws,key in anchors.items():
    report=run(restored,"--workspace",ws,"audit","--anchor",key,"--diagnostics")
    print(ws,report['tasks'],report['index_ready'])
```

Получено: different True, verified 2, lab 1 True, other 1 True. Запись после backup ожидаемо осталась только в исходнике. Инструкция в docs/storage.md. Команда `python -m unittest tests.test_store tests.test_storage_lab tests.test_staged_index tests.test_history_file tests.test_search_embeddings` — 60/60. Переключение рабочих клиентов, аварийное отключение и POSIX не проверены.

**Подтверждено.** Обе области восстановлены с прежними якорями и готовыми индексами.
