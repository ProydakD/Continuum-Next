# fix_plan — патч 2.7.3

**Статус: передан координатору для независимой приёмки.** ID клиента `/root/fix_plan`. Запрошены `gpt-6.3-astra`, `xhigh`; фактическая модель и усилие клиентом не подтверждены. UTC 2026-12-26 07:25–07:31:38 (интервал анализа, изменений и замеров роли). Windows, PowerShell, Python 3.13.9, mcp 2.3.0. Только локальные файлы и временные БД. IDE `mcp__jetbrains_webstorm__list_directory_tree`: копия не открыта в IDE, чтение через PowerShell. Никаких изменений рабочего профиля, внешних запросов, записей Git или правок тестов.

- Вход: `C:\Users\User\Documents\ChatGPT\Continuum-Next\.work\CN273-T6` (`$kit`).
- Изолированная копия: `C:\Users\User\AppData\Local\Temp\cn273-b074-t6\plan` (`$plan`), выданный координатором git archive `b0741a9e134ab46352cd19805a2048eb46646940`.
- SHA-256 исходных данных:

```text
6b4339beeb463c708869863d34f76f4102a63eb80c82373ab9f8df71ffcca582  START.md
5878d0d88aedcc202b53ed77e35194a665572a96ee5db78c3b389c68b8a00dad  TEAM.md
9eb102948351d56f9c327f3946a4d1eb9841c2bf78b6cf1aef5145be15bfce31  FIX-2.7.3.md
f00823ef8af688a699e2ea1e1557a282d3b2b013be5fdc52d690beb51ddd5042  agents/fix_plan.toml
dad87511a56250ebd17c07ec9fa038a702b6de43ccd4f0060c022e7b49c0da0c  tools/check_273.py
20d5c7575a491a437c7e0a6b6a393e3297f3198a1bcac0549334c28ddb058a85  tools/extra_273.py
59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3  $plan/artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl
```

## Выбор порядка фильтров до правки

Координатор подтвердил красный тест 07:25:43 UTC. До правки согласован следующий порядок. В `continuum_next/planning_history.py:300–314` исходный фильтр давал набор `_separate_signs` только известным цели методам. При неполной карте один и тот же посторонний факт выбрасывал непривязанное наблюдение из сравнения и оставлял второму право голоса.

1. Отсечь недопустимые попытки. Затем сверить конкретное измерение, его источник, знак, связь, предпосылки и препятствия. Для всех `observed` донора нужен один и тот же срез: только если каждый действующий противоположный факт доказанно вне цели, он не мешает сравнению. Сохранены исходные проверки 2.7.2; у текущей задачи набор отделённых знаков пуст. Внеплановые `refuted` не получают послабления.
2. Установить связь по карте только после проверки измерения. В сравнение войдут все пригодные наблюдения внутри донора. В кандидаты на голос — только явные методы цели с классифицированным исходом. `conflict_groups` сравнивает пары по методам, при нехватке привязки — по подписи и множеству гипотез. Само сравнение не переносит опыт между задачами.
3. Оставить существующий порядок: `source_conflict` проверяется до удаления спорных голосов и дедупликации, иначе можно потерять право вето. Один источник даёт максимум один голос по методу. В текущей задаче действуют прежние локальные отказы.
4. Один изменённый участок в расчёте; дополнительных SQL, проходов по фактам и перебора пар нет. Повторно используется построенный один раз на донора набор. Дополнительно пригодные строки попадают в существующие группировки по ключу. Численные замеры 256/1024/4096 — зона координатора, эта роль не оценивает выигрыш.

Обновлены обе версии, демонстрация, README, журнал и правила Python/CLI/MCP. Изменённые файлы в `$plan` проверены повторным `Get-FileHash` (0), кодировка UTF-8 без BOM, LF, последняя строка завершена.

| Путь | SHA-256 2.7.2 | SHA-256 2.7.3 |
|---|---|---|
| `continuum_next/planning_history.py` | `d72940b2ccda724589cd150b3144f535210da55bfc8167da91a787cefb225809` | `bfc655328da4fd2d6148f40ba71386a558c98f796865178ca6d98f67d015e836` |
| `continuum_next/__init__.py` | `1fd95fadbf4452e2729871f78e0bc2c8328913faf380c201c2dd5006e6641cc8` | `1d58b3cf5bdee154a3a99a37ec73f4a665bf020ee4ed07ca1983a38bea76ed26` |
| `pyproject.toml` | `0bf229f3ffae9c2854d60d665e17fcc793c2868c5ac96198d51e81670a37a3fc` | `0b8473892590f7e48c4019fad4600a268ebc4278331e9374f8433a49c31ebc8c` |
| `README.md` | `50945521242888da183e585e25f2d9da5758ee1578dd503784a94bdf8fa1166c` | `c95a32b14ee16d0863579e654e1b1abba6c61277a53774b6cfca27f9b15363ad` |
| `CHANGELOG.md` | `3420ea52e7038600f13519b5bc3a60994b5cb300b23515e0aa74797f215baf3b` | `0268d969a2837325711a07f7b96254e881b0bf714363f89c10e4f4d42e3d4ef6` |
| `examples/planning_session.py` | `fbcb7b55b4d3d92975eb329adb423f8d2b5c4d3b648ccfad606141d1ca4d47d3` | `792c50fe64fe2e5b66fcfa66541efa1f0f01cf1229241ef38732121e8088f6b3` |
| `docs/planning.md` | `00ef403019511fa33a05e47ab01cad483c6667d06875899b64c61954f9a786ae` | `663a00d9f920542da00c444f403d28d525f9971436e18802ab658610b7c35c45` |
| `docs/planning-experience.md` | `e956eb8d44b5f682b7f93732b71f2ade7a55878a8ad37a3a92d8680b2d24584a` | `761bd82a64b0b918530c74c137f7cc49c9420832ca20b0706722f253d5a58baa` |

## Прогоны из $plan

| Команда | Код | Наблюдение |
|---|---:|---|
| `python -B -X utf8 -m examples.planning_session demo`, 2.7.2 | 0 | north → south 2/3, прямой замер west, verified; демонстрация не содержала спор |
| A ниже, до и после | 0, 0 | При добавлении stage у 2.7.2 появляется один голос и меняется выбор note_rank. У 2.7.3 все 9 запросов возвращают north, обе строки спорные |
| `python -I -S -B -X utf8 "$kit/tools/check_273.py" --repo "$plan" --stage after` | 0 | 216/216, 0 смен выбора; legacy 14/14, 7 разрешений, 7 запретов |
| `python -I -S -B -X utf8 "$kit/tools/extra_273.py" --repo "$plan" --stage after` | 0 | 72/72; foreign_miss_votes=0 |
| `python -B -X utf8 -m examples.planning_session demo`, 2.7.3 | 0 | north → south 2/3 → north 1/2, обе строки conflicting_observations. Сдача до местного подтверждения заблокирована, после него verified |
| `python -B -X utf8 -m unittest discover -s tests -p 'test_272_history.py' -v` | 0 | 5/5, в том числе приоритет конфликта источника и проверка предпосылок |
| B ниже, 2.7.3 и оригинальный модуль из принятого wheel 2.7.2 | 0 | `same rankings 248 other changes 0` — полные ответы Python совпали структурно на всех 248 историях |
| C ниже, 2.7.3 | 0 | 6/6 полных ответов Python = CLI JSON = реальный MCP stdio; коды CLI 0, MCP без ошибок |

Первичные диагностические ошибки оболочки: `rg` с необработанной маской пути Windows (1), повтор с `-g'*.py'` по каталогу (0); массивы PowerShell `Select-Object -Index` (ошибка cmdlet, итоговый процесс 0), повтор с `((0..60)+(110..160))` (0); проверка LF через `python -c` потеряла кавычки списка (1), повтор через stdin (0). Не касались продуктовых тестов.

### A. Наблюдение до и после на Store с временным watch

Запуск каждого блока ниже: передать код через stdin в `python -B -X utf8 -` из соответствующего дерева.

```python
from examples.planning_session import TARGET, Path, tempfile, prepare, journal, record, calibration, experiments, measure, _sample
with tempfile.TemporaryDirectory() as work:
    root = Path(work) / "lab"
    uid, prior, policy = prepare(root)
    db = journal(root)
    cal = record(db, prior, 3, calibration(root))
    plans = {p["id"]: p for p in experiments()}
    alias = dict(plans["test.west"], id="control", text=plans["test.south"]["text"])
    proof, trial = measure(root, "west", suffix=".control")
    stage = _sample(root, "west", "stage", "stage", ".stage")
    trial["experiment"] = alias["id"]
    cal = record(db, prior, cal, [alias, proof, trial])
    for phase in ("before", "stage", "withdrawn"):
        if phase != "before":
            entry = stage if phase == "stage" else dict(kind="withdraw", target=stage["id"], reason="control")
            cal = record(db, prior, cal, [entry])
        for obj in ["score", "one_probe", "note_rank"]:
            r = db.recommend(uid, **TARGET, policy=policy, objective=obj, compare_history=True)
            print(phase, obj, r["recommended"], [(i["estimate"],i["hits"],i["sources"]) for i in r["ranked"] if i["id"]=="test.south"], [(i["reason"],i["used"]) for i in r["observations"]])
```

2.7.2 в состоянии stage:

```text
stage score test.north [('2/3', 1, 1)] [('counted', True), ('conflicting_evidence', False)]
stage one_probe test.north [('2/3', 1, 1)] [('counted', True), ('conflicting_evidence', False)]
stage note_rank test.south [('2/3', 1, 1)] [('counted', True), ('conflicting_evidence', False)]
```

2.7.3 в состоянии stage (также до его добавления и после отзыва, как и у 2.7.2 без stage для west):

```text
stage score test.north [('1/2', 0, 0)] [('conflicting_observations', False), ('conflicting_observations', False)]
stage one_probe test.north [('1/2', 0, 0)] [('conflicting_observations', False), ('conflicting_observations', False)]
stage note_rank test.north [('1/2', 0, 0)] [('conflicting_observations', False), ('conflicting_observations', False)]
```

### B. Контроль побочных изменений относительно модуля 2.7.2

Заменяется только импорт планировщика на время сравнения; это не установка и не полная проверка wheel.

```python
import sys
import difflib, zipfile, hashlib, types
from pathlib import Path
from unittest.mock import patch
from continuum_next import planning
sys.path.insert(0,"tests")
from test_270_planning import choose, packet
from test_272_history import small_histories
wheel = Path('artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl')
assert hashlib.sha256(wheel.read_bytes()).hexdigest() == "59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3"
module = "continuum_next/planning_history.py"
with zipfile.ZipFile(wheel) as z:
    orig = z.read(module)
assert hashlib.sha256(orig).hexdigest()=="d72940b2ccda724589cd150b3144f535210da55bfc8167da91a787cefb225809"
print(''.join(difflib.unified_diff(orig.decode().splitlines(True), Path(module).read_text(encoding="utf-8").splitlines(True), fromfile="2.7.2", tofile="2.7.3")))
prev=types.ModuleType("continuum_next._planning_history_272")
prev.__package__="continuum_next"
exec(compile(orig,str(wheel)+"!"+module,"exec"),prev.__dict__)
total=rows_changed=0
for name, history in small_histories():
    current=packet()
    with patch.object(planning, "planning_history", prev):
        before=choose(current,history)
    after=choose(current,history)
    assert before["ranked"]==after["ranked"] and before["recommended"]==after["recommended"],name
    rows_changed+=int(before!=after)
    total+=1
print("same rankings",total,"other changes",rows_changed)
```

### C. Пример: три интерфейса и размер ответов

```python
import asyncio, json, tempfile, subprocess, sys
from pathlib import Path
from continuum_next import Store
from continuum_next.ledger import canonical
from mcp import Client, StdioServerParameters
async def check(root, disputed):
    prep = [sys.executable, "-B", "-X", "utf8", "-m", "examples.planning_session", "prepare", str(root)]
    if disputed:
        prep += ["--dispute"]
    task = json.loads(subprocess.check_output(prep))["task_id"]
    db, watch, file = root/"bench.db", root/"watch.json", root/"policy.json"
    store = Store(db, watch=watch, create=False)
    argv = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(db), "--watch", str(watch)]
    params = StdioServerParameters(command=sys.executable,args=[*argv,"serve"])
    async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
        for goal in ("score", "one_probe", "note_rank"):
            args = dict(version="v1", conditions="bench", policy=json.loads(file.read_bytes()), objective=goal, direct_confirmation=True, compare_history=True)
            answer = store.recommend(task, **args)
            call = [sys.executable,*argv,"--json","recommend",task,"--version","v1","--conditions","bench","--policy",str(file),"--objective",goal,"--direct-confirmation","--compare-history"]
            cli = json.loads(await asyncio.to_thread(subprocess.check_output,call))
            reply = await client.call_tool("continuum_recommend",dict(task_id=task,**args))
            assert not reply.is_error and answer == reply.structured_content == cli
            south = next(i for i in answer["ranked"] if i["id"]=="test.south")
            assert (south["hits"],south["sources"],south["estimate"]) == ((0,0,"1/2") if disputed else (1,1,"2/3"))
            assert answer["recommended"] == ("test.south" if not disputed and goal=="note_rank" else "test.north")
            size = len(canonical(answer).encode())
            assert size <= 24576
            print("dispute",disputed,goal,answer["recommended"],south["estimate"],size)
with tempfile.TemporaryDirectory() as work:
    for disputed in (False,True):
        asyncio.run(check(Path(work)/str(disputed), disputed))
```

```text
dispute False score test.north 2/3 2194
dispute False one_probe test.north 2/3 2318
dispute False note_rank test.south 2/3 2193
dispute True score test.north 1/2 2646
dispute True one_probe test.north 1/2 2770
dispute True note_rank test.north 1/2 2630
```

Это проверка разработчика по исходникам, не решение о выпуске. Независимые тесты, интеграция, замеры, сборка, откат и приёмка переданы назначенным ролям.
