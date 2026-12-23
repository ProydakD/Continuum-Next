# 014 · Видимость незавершённой копии

Store.backup резервирует итоговое имя до копирования и аудита. Можно проверить запись при открытом WAL, а можно воспроизвести чтение до завершения аудита. Выбран второй случай: читатель может принять ещё не проверенный файл за готовый.

Команда `python -` в worktree на fda7cbb:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store, IntegrityError
from unittest.mock import patch
with TemporaryDirectory() as d:
 a=Store(Path(d)/'a.db')
 a.create_task('A','B','C')
 target=Path(d)/'out.db'
 def fail(*args):
    print("during",target.exists())
    if target.exists(): print('readable',Store(target,create=False).bootstrap()['tasks'][0]['title'])
    raise IntegrityError('reject')
 try:
    with patch.object(Store,'audit',fail): a.backup(target)
 except IntegrityError: print("after",target.exists())
```

Вывод: `during True`, `readable A`, `after False`. Точка отказа искусственная, БД настоящая. Удаление после ошибки не предотвращает раннее чтение.

**Подтверждено.** До отказа аудита другая сессия уже прочитала задачу A.
