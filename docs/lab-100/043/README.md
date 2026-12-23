# 043 · Утверждения unittest в фикстурах

При ошибке unittest уже предлагается попытка. Сравнить AssertionError из setUp с провалом метода или проверить таймаут Node? Выбираю фикстуру: там возможен такой же срыв до запуска проверки.

Запустил TextTestRunner в Python 3.13.9. У всех трёх ошибок одинаковый итог FAILED (failures=1) и заголовок FAIL: test_body. Различается имя кадра; положительный контроль passed=True. Сокращённый вывод различить нельзя.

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
    print(mode,_summary(stream.getvalue()),stream.getvalue())
```

Подтверждено: setUp и tearDown, как и тело, дали failed, хотя тест в первом случае не запускался.
