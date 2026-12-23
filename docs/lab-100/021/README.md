# 021 · Чужой коммит между подготовкой и публикацией индекса

staged_index.acquire меняет транзакцию после подготовки. Можно попробовать запись в ту же область либо запись в другую область. Проверю обе: отличить необходимый отказ от ложного конфликта на уровне файла.

В test_staged_index проверены соединения одного процесса, поэтому здесь дочерний Python и другая точка вмешательства. `python -`:

```python
from pathlib import Path
import subprocess,sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from continuum_next import Store,ConflictError,staged_index
with TemporaryDirectory() as d:
 a=Store(Path(d)/'db')
 a.create_task("a","b","c")
 acquire=staged_index.acquire
 def write(*args):
    subprocess.run([sys.executable,'-c','import sys; from continuum_next import Store; Store(sys.argv[1]).create_task("peer","b","c",sys.argv[2])',str(a.path),ws],check=True,timeout=20)
    return acquire(*args)
 for ws in ('other','lab'):
    with patch.object(staged_index,'acquire',write):
        try: print(ws,a.rebuild_index(staged=True)['tasks'])
        except ConflictError as e: print(ws,str(e))
    print('events',a.audit()['events'],a.audit('other')['events'])
 print('retry',a.rebuild_index(staged=True)['tasks'])
```

other: возврат 1, события 1/1; lab: ConflictError, события 2/1; повтор: 2. Синхронизация перед acquire, не испытание длительности блокировки.

**Подтверждено.** Другой процесс записал в обе области; повтор нужен лишь при изменении своей.
