# 044 · Распознавание срыва фикстуры

По 043 не хватает статуса: считать любой AssertionError срывом или искать traceback setUp/tearDown? Выбираю узкую проверку кадра, включая async-фикстуры, чтобы не потерять обычные провалы.

Добавил фильтр traceback для failures. python -B -m unittest discover -s tests -p test_suggest_signals.py: 3 OK. Для async пока проверены только строки кадров. Метод-помощник с тем же именем может дать консервативный отказ, по одним счётчикам различения нет.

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
for mode in ['setup','body','cleanup','pass']:
    stream=io.StringIO()
    unittest.TextTestRunner(stream=stream).run(Case('test_body'))
    print(mode,_summary(stream.getvalue()))
```

Исправлено: Обе синхронные фикстуры дали попытку, тест и контроль сохранили свои исходы.
