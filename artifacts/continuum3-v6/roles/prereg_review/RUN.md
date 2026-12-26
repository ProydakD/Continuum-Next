# Transfer6 · независимая проверка до final

## Решение по запечатанной регистрации · 2026-12-26 08:31:51 UTC

**К новым финальным назначениям не допущена ни одна серия.** Решения по I–VI:
[decision.json](decision.json), SHA-256
`7400d926ce75fb56afdd182f8d12391439158dd474efb394d4196a070e7bcf8d`.
Это решение относится только к [регистрации](../../registration.json)
от 08:29:24 UTC, не к выпуску исправления 2.7.3. Закрытые входы и результаты
не создавал, не открывал и не запускал. Регистрация фиксирует открытые пилоты
после их выполнения, а не превращает их в подтверждающую серию.

| Серия, check | Соперник | Основной эффект [нижняя; верхняя] | Защита [нижняя; верхняя] | Требуемые нижние границы |
|---|---|---|---|---|
| I, 4 | COVER | 0 [−82,02; +82,02] п.п. | +7,8125 [−77,00; +80,33] п.п. | +5 / −2 п.п. |
| II, 3 | FULL, дополнительно SQL | +25,42 [12,92; 34,94]% | +11,87 [−54,40; +46,61]% | +15 / −5% |
| III, 8 | MIX | +0,48055 [−0,05377; +1,10973]% | +0,08745 [−0,34648; +0,49097]% | +3 / −1% |
| IV, 1 | SQL | Не запускалась | Не запускалась | +5 / −2 п.п. |
| V, 3 | SQL EXACT | 0 [−89,82; +89,82] п.п. | 0 [−87,24; +87,24] п.п. | +5 / −2 п.п. |
| VI, 8 + отдельные 8 admit | combined / Astra с резервом | Не запускалась | Не запускалась | +5 / −2 п.п. |

Таблица описывает только открытые check-пилоты. На IV и VI считались
только локальные контроли, не модели. В расчёте нет округления до сравнения.
У III только защитная граница численно проходит; малый бутстрэп не подтверждает
покрытие. Нельзя ни утверждать эффективность, ни исключать порог в популяции
по этим пилотам. Использование check для выбора соперника не заменяет
независимых проектов.

- **I.** В [check](../provenance/check/summary.json) COVER дал 45
  доказанных исходов на подменах против 44, 29 и 13 у остальных допустимых
  баз. TRACE: 45/64, первые пробы иные в 33/64; затраты 152 против 128 на
  каждой панели. Потолок судьи над COVER: (64−45)/64 и (32−24)/64.
  Основная панель различима, но нет выигрыша по точке. Необходим новый
  обоснованный размер и проверка устойчивости к форме связей.
- **II.** В [плане](../performance/check-design.json) зафиксирован один OPT
  до check. [Сверены](../performance/check273/diagnostic.json) 54 из 54
  назначений, минимум 130 записей, три ветви, шесть повторов. Время циклов
  суммарно 438,447 с. На широком графе p95 ухудшилась на 54,40%; исключение
  одной семьи меняет вывод. Разброс p95 между повторами 30–120% по отчёту.
  Нужны выделенная машина и отдельная калибровка. Диагностические расширения
  не увеличивают число проектов check. OPT/FULL не доказывает превосходства
  над SQL: отношение T OPT/SQL ≈8,14.
- **III.** По [точным ценам](../migrations/selection.json) MIX дешевле
  остальных пяти баз на main. Различны 403/10 368 и 198/10 368 первых проб.
  При обязательной цене 1,846246 против 2,009603 у MIX потолок экономии
  около 8,129% на main; он требует знания маршрута и не доказывает
  достижимость политикой. В 48 парах совпадают первые два ответа, но
  различается оптимальная третья проба. Остаётся ограничение условной
  выборки защитной панели. Нужна проверка на независимо размещённых сдвигах.
- **IV.** [Реальный пилот](../sessions/RUN.md): p01 только dev, p02 только
  check. Факты и первые чтения FULL и SQL совпали 2/2; первый поиск различался
  1/2, замена порядка воспроизвела различие. Это не свидетельство лучшей
  правки. Даже одна полная победа дала бы лишь −99,78 / −99,58 п.п.
  Нет разрешения на передачу реального корпуса и подходящего независимого
  набора для final. Нужен также зафиксированный сильный отбор SQL.
- **V.** Учтены все три исходно перечисленных проекта, а не только первый.
  На 65 536 событиях [EXACT и HYBRID](../retrieval/summary.json) равны
  по полноте и отказам, EXACT быстрее (136 213 300 против 1 098 839 600 нс).
  При FULL и EXACT в каждой панели 12/12: улучшать нечего. Медиана
  построения 514,581 против 12,488 с. Одинаковое качество не означает
  одинаковых затрат. Отдельная [проверка баланса](../worlds/balance/RUN.md)
  не переизмеряет ветви и не устраняет смещение исходной панели.
- **VI.** [Выбранное правило](../adviser/winner.json) на check: 64/64
  против 48, 48, 32. На [отдельном admit](../adviser/summary.json)
  и правило, и независимый судья дали 64/64, без сигнала 32/64; цена
  правила 64 пробы. Есть сигнал, нет резерва сверх правила. Модельный
  эксперимент в этой постановке не предлагать даже при снятии паузы.

### Что проверено после фиксации

Из корня, 08:29:54–08:30:00 UTC, код 0. На повторе выбрать новый каталог.

~~~powershell
python -B -X utf8 -m experiments.continuum3_v6.prereg_review --kit .work/CN273-T6 --out artifacts/continuum3-v6/roles/prereg_review/check --expected 49db2e72a9cfdbd87be264990ac163c891b3ce29a070f5f303e24b2dbb934fe0
~~~

stdout: `seal.json 6a7cd73e8b67f6bf5fbe0d0b04ede059f8f5be8be867b5427a6d56d0606bea9d`,
stderr пуст. Все 961 вход от корня и 125 от комплекта совпали. Внешний
SHA регистрации передан координатором отдельно. Принятый wheel:
`49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b`.
В [очереди](../../queue/manifest.json) SHA-256
`c9a663fcb360005cf5b8969d7e43e26523d3bdac4d48917af8d3fc3d15c40817`
совпали оба источника, сводный журнал и четыре части: 9 + 9 и 64 + 64
назначения. Это открытая очередь, не final. owner_hold, authorized=false,
внешних запросов 0. Стоимость будущих обращений не определена,
соблюдение потолка $10 не подтверждено. Запрет действует независимо
от статистики.

Прямой пересчёт из открытых строк через `python -B -X utf8 -` (код 0):
проверены пары, совпадение четырёх ролевых экспортов и общего реестра,
нулевые violations и 36/36 строк. Воспроизведены восемь оценок и интервалов
до 1e−12 от [сводки](../../analysis/analysis.json): инверсия E в логарифмах;
для затрат обе ветви и панели с одинаковыми индексами по отсортированным
проектам, PCG64(273061, затем 273062), по 200 000 выборок, ранги 417/199584.
Это не аудит всех дочерних квитанций и не подтверждение независимости.
[Оценка мощности](../../analysis/power.json): при текущих n совместный
проход после проверок 0/10 000 во всех четырёх автономных сериях,
для II до проверок 3018/10 000. Двухточечное приближение затрат и
эмпирические пилоты не гарантируют мощность при новом n. Нет отдельного
запечатанного плана независимых финальных назначений с обоснованной мощностью
и ресурсами. Новые финалы требуют новой регистрации и пересмотра допуска.

<details>
<summary>Независимый пересчёт и сверка источников — команда из корня</summary>

~~~powershell
@'
import json, hashlib, math, statistics, numpy as np
from pathlib import Path
from fractions import Fraction
from experiments.continuum3_v6.prereg_review.__main__ import best_lower
a=Path("artifacts/continuum3-v6")
j=lambda p: json.loads((a/p).read_bytes())
rows=lambda p: [json.loads(b) for b in (a/p).read_bytes().splitlines()]
sha=lambda p:hashlib.sha256((a/p).read_bytes()).hexdigest()
r=j("registration.json")
assert r["descriptors"]==json.loads(Path(".work/CN273-T6/profiles/metrics.json").read_bytes())
q=j("queue/manifest.json")
assert r["queue_sha256"]==sha("queue/manifest.json") and q["state"]=="owner_hold" and not q["authorized"] and not q["external_requests"]
assert q["assignments_sha256"]==sha("queue/assignments.jsonl")
for name, meta in q["parts"].items():
 assert meta["queue_sha256"]==sha("queue/"+name)
 print(name,len(rows("queue/"+name)))
assert sum(len(rows("queue/"+p)) for p in q["parts"])==len(rows("queue/assignments.jsonl"))==146
for role, src in zip(["sessions","adviser"],q["sources"]):
 assert sha("roles/"+role+"/queue-input.jsonl")==src["sha256"]
print("queue verified",sha('queue/manifest.json'))
profile=j("analysis/analysis.json")
roster=j("analysis/roster.json")
observations=rows("analysis/rows.jsonl")
assert len(observations)==36 and not any(x["violations"] for x in observations)
for series, role in zip(["I","II","III","V"],["provenance","performance","migrations","retrieval"]):
 assert sorted(roster[series])==sorted(j("roles/"+role+"/roster.json")[series])
 block=rows("roles/"+role+"/rows.jsonl")
 assert all(x in observations for x in block) and len(block)==2*len(roster[series])
 n=len(roster[series])
 for name in (series,series+"_guard"):
  source=sorted([x for x in block if x["metric"]==name],key=lambda x:x["project"])
  assert [x["project"] for x in source]==sorted(set(roster[series]))
  spec=r["descriptors"]["metrics"][name]
  assert all((x["candidate"],x["reference"])==(spec["candidate"],spec["reference"]) for x in source)
  x=np.array([z["a"] for z in source]);y=np.array([z["b"] for z in source])
  if series in ("I","V"):
   m=(x-y).mean()
   def lb(d):
    w=.999 if name.endswith('_guard') else .5
    terms=[(.999,w)]+[(2**(-k),(1-w)/16) for k in range(1,17)]
    lo,hi=-1.,1.
    for _ in range(53):
     t=(lo+hi)/2
     logs=[math.log(c)+math.fsum(math.log1p(l*(z-t)/(1+t)) for z in d) for l,c in terms]
     p=max(logs)
     if p+math.log(math.fsum(math.exp(z-p) for z in logs))>=math.log(480): lo=t
     else: hi=t
    return lo
   ci=[lb(x-y),-lb(y-x)]
  else:
   contrast=(lambda x,y: 1-np.exp(np.log(x/y).mean(axis=-1))) if series=="II" else (lambda x,y:1-x.sum(axis=-1)/y.sum(axis=-1))
   m=contrast(x,y)
   for i,seed in enumerate((273061,273062)):
    ix=np.random.Generator(np.random.PCG64(seed)).integers(n,size=(200000,n))
    est=np.sort(contrast(x[ix],y[ix]))[[416,199583]]
    np.testing.assert_allclose(est,profile["metrics"][name]["diagnostics"]["raw_intervals"][i],rtol=0,atol=1e-12)
    if i==0:ci=est.tolist()
  np.testing.assert_allclose([m,*ci],[profile["metrics"][name]["effect"],*profile["metrics"][name]["interval"]],rtol=0,atol=1e-12)
  print(name,n,float(m),ci,"pass_lower",ci[0]>=spec["minimum"])
i=j('roles/provenance/check/summary.json')
print('I',i['base'],[(p,{k:(v['proofs'],v['possible']) for k,v in m.items() if k in ('COVER','TRACE','MERGE','INFLUENCE','SPLIT')}) for p,m in i['scores'].items()])
ii=j('roles/performance/check-design.json')
print("II",ii["candidate"],ii["eligibility"],ii["utc"])
diagnostic=j('roles/performance/check273/diagnostic.json')
print("II trials",diagnostic['status'],min(x['write_count'] for x in diagnostic["trials"]))
iii=j('roles/migrations/selection.json')['scores']
print('III',sorted(iii,key=lambda k:(list(map(Fraction,iii[k])),k)))
v=j("roles/retrieval/summary.json")
print('V',v['reference'],v['selection'])
vi=j('roles/adviser/summary.json')
print('VI',vi['check']['winner'],list(vi["admit"]))
print("IV/VI optimistic bounds",[(n,best_lower(n,False),best_lower(n,True)) for n in (1,8)])
print("all verified")
'@ | python -B -X utf8 -
exit $LASTEXITCODE
~~~

</details>

## Открытый этап, 2026-12-26 07:39–07:45 UTC

На этом этапе **допуск не выдавался**. Регистрация и результаты check ещё
готовились. Роль клиента `/root/prereg_review`; отдельный UUID не показан.
Запрошены GPT-6.3 Astra, xhigh; фактические модель и усилие не подтверждены.
Корень Continuum-Next, main `b0741a9e134ab46352cd19805a2048eb46646940`,
Windows, CPython 3.13.9. Проверяющий не импортирует решателей и судей,
не открывает закрытые входы и не выполняет запросы к моделям.

В [журнале](preflight.log.json) указаны точные команды, UTC, коды возврата,
stdout, stderr и SHA-256 исходных файлов, тестов и открытых свидетельств.
[Результат](preflight/preflight.json) содержит SHA-256 15 файлов комплекта
и реестра, а также неокруглённые расчёты; SHA-256 результата
`e07c3079a6f6ec9d4fe56c0d9f294464f09001eff1b848d32f441dd9cf6bcbfb`.
Повтор из корня с новым выходным каталогом ([машинные команды](commands.json)):

~~~powershell
python -B -X utf8 -m unittest -v tests_transfer6.test_prereg_review
python -B -X utf8 -m experiments.continuum3_v6.prereg_review --kit .work/CN273-T6 --out .work/t6/prereg_review/repeat/preflight
~~~

Оба кода 0. Пройдены 4 теста, включая отказ при подмене регистрации, файла,
двусмысленном ключе и недопустимом пути. Проверка сверяет конкретные байты,
но сама по себе не подтверждает полноту регистрации, права на передачу
материалов или соблюдение временного порядка. Режим без `--expected` читает
лишь комплект и открытый реестр `roles/stats/families.jsonl`.

### Необходимые пределы, не расчёт мощности

Для каждой ставки λ положительные множители E имеют фиксированное среднее
при фиксированной средней парной разности d. Неравенство среднего
геометрического и арифметического ограничивает каждое произведение сверху
значением для одинаковых d во всех проектах. Сумма с положительными весами
сохраняет эту границу. Проверка в логарифмах при θ = заданный порог и E ≥ 480
даёт безусловно необходимый минимум числа независимых проектов на такой
наблюдаемой средней разности. Это не число повторов и не обещание успеха.

| Средняя разность на основной панели | 100 п.п. | 25 п.п. | 10 п.п. | 8 п.п. | 6 п.п. | ≤5 п.п. |
|---|---:|---:|---:|---:|---:|---:|
| Минимум проектов для нижней границы +5 п.п. | 11 | 40 | 148 | 244 | 725 | недостижимо |

Для защиты −2 п.п. при среднем нуле нужны как минимум 306 проектов,
даже одни победы требуют 9. У шести побед нижняя основная граница
−36,2892 п.п. Доли и знак проверены независимо от модуля stats. В II и III
эти пределы неприменимы: нужен парный бутстрэп проектов и проверка шума,
устойчивости и покрытия. Условные сценарии мощности без данных check
не разрешают запуск.

### Условия по направлениям

Открытые 48 строк родительского реестра сверены по project, group, content
и structure в каждой серии; повторов не найдено. Это верхняя оценка числа
доступных семей, **не исполненные назначения и не доказательство независимости**.
Одинаковые шаблоны, общие владельцы, копии и изменение ID требуют отдельной
проверки. Ни одно открытое семейство нельзя перенести в подтверждающий набор.

| Серия | Предварительная проверка и требование к решению |
|---|---|
| I | 4 check: все победы дали бы нижнюю границу −64,01 п.п. Приоритет выбора допустимого BASE_I: основной успех, чистые случаи, меньшая цена, ID. Нужна оценка верхней достижимой доли сверх этой базы по ячейкам. Успех требует доказательства, а не угадывания. |
| II | Пилот SQL отдельно от сравнения OPT/FULL. Обязательны выбранный на check корректный OPT, SQL, принятый wheel, остановки до/после COMMIT, полные повторные часы, ≥100 записей на проект, одинаковый контракт. Шесть перестановок × три ветви = 18 запусков на проект без контролей. |
| III | 8 check. Сначала допустимость и полнота, далее минимум C основной, защитной, ID для одной общей базы. Потолок — 1 минус отношение средних обязательной свежей цены и цены базы. В Worlds/1 на level=1 первые две встречи заданы как сменившиеся: это условные пары, не случайные локальные правки. |
| IV | Шесть репозиториев первоначального поиска — не шесть принятых семей. Даже 6/6 побед недостаточно. Нужны обе панели, восстановление в новом процессе, разные проверяемые истории, неизменность первой сдачи и сильный SQL; статус owner_hold. |
| V | 3 check: лучшие мыслимые −79,65 п.п. Точные поля, связи и активность допускают точный SQL. Выбор по чистым наборам, отказам, меньшему времени и ID. Отзыв в первых 256 событиях не подтверждает баланс середины и конца 65 536. Размер одной выдачи ≤8 записей и ≤4096 байт. |
| VI | 8 check и отдельно 8 admit: на восьми лучшие мыслимые −15,21 п.п. Признак kind+signal детерминирует полезность по контракту. Если сильное правило достигает потолка, выигрыш невозможен. Нужна фиксация rules по успеху, цене и ID до admit. Имитатор не заменяет Decisions и Astra; owner_hold. |

Дополнительные открытые источники на момент чтения: `roles/worlds/RUN.md`
SHA-256 `ca6e85fb063a91b5f15f88f493af096f04eadc6d51db4e3dccfaa453e888d408`,
`roles/transport/RUN.md` `cc6e3d1ca96cc94814c9c46855c5daacc3868d8f079a18aa7a83adc0c48d194`,
`experiments/continuum3_v6/migrations/METHOD.md`
`62d085cba914f494ba961bbcf2a2c649986e5fa4491af47325304b64f7521e81`.
Общий бюджет IV+VI $10 не снимает паузу и не доказывает покрытие расходов.
Тарифов и usage нет. Внешние вызовы этой роли: 0.
