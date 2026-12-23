# 045 · От предпросмотра до записи

В 044 проверялся парсер. Проверить настоящую запись после ручного принятия или запуск async? Выбираю запись, поскольку попытка не должна становиться свидетельством, а стек не должен попадать в текст.

На временной базе без project_version, seconds, cost получены attempt_needs_project_version_seconds_cost, recorded=False и пустой published. С синтетическими метаданными (не замер времени) recorded=True, опубликованы только два ID из предпросмотра; в entries нет стека. Автоматический режим не проверялся.

Воспроизведение из корня: python -B - (stdin):

```python
from continuum_next.suggestions import _summary
import io, unittest
class Case(unittest.TestCase):
    def setUp(self):
        if mode=='setup': self.fail('fixture')
    def test_body(self):
        if mode=='body': self.fail('check')
    def tearDown(self):
        if mode=='cleanup': self.fail('fixture')
for mode in ['setup']:
    stream=io.StringIO()
    unittest.TextTestRunner(stream=stream).run(Case('test_body'))
    output=stream.getvalue()
from continuum_next import Store
from continuum_next.suggestions import suggest,save_suggestions
from pathlib import Path
from tempfile import TemporaryDirectory
with TemporaryDirectory() as d:
    store=Store(Path(d)/'db',actor='qa')
    key=store.create_task('case','verify','run',version='v1')['id']
    store.claim_task(key,expected_revision=1)
    rows=[dict(check='sample',conditions='lab',source='ci:sample',project_version='v1',seconds=1,cost=0,output=output)]
    view=suggest(store,key,rows)
    print(view['candidates'],view['skipped'])
    saved=save_suggestions(store,key,rows,expected_revision=2,result='review',next_step='retry',release=False,accept=view['digest'])
    print(saved['recorded'],saved['published'])
```

Подтверждено: Без метаданных сохранения нет; с ними опубликованы claim и attempt без evidence.
