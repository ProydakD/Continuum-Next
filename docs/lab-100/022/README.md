# 022 · Стоимость проверки staged под блокировкой

Отказ при изменении журнала нужен, однако EXCEPT строит временную структуру под BEGIN IMMEDIATE. Альтернативы: сравнивать лишь seq (потеряем обнаружение подмены) или выполнить точное сравнение строк по ключу seq. Измерю второй вариант на копии структуры events.

Сравниваем только SQL под блокировкой; синтетические строки не предназначены для replay. `python -`:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import statistics,time
from continuum_next import Store
with TemporaryDirectory() as d:
 a=Store(Path(d)/'db')
 with a._tx(write=True) as c:
    rows=((i,'lab',str(i),1,'a',1,'created',None,'{"title":"'+str(i)+'","body":"'+'x'*1800+'"}','0'*64,'1'*64) for i in range(1,3001))
    c.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)",rows)
    c.execute("CREATE TEMP TABLE staged_events AS SELECT * FROM events")
    base="SELECT (SELECT COUNT(*) FROM staged_events)=(SELECT COUNT(*) FROM events WHERE workspace='lab') AND NOT EXISTS ("
    old=base+"SELECT * FROM staged_events EXCEPT SELECT * FROM events WHERE workspace='lab')"
    cols=[r[1] for r in c.execute('PRAGMA table_info(events)')]
    new=base+"SELECT 1 FROM staged_events s LEFT JOIN events e ON e.seq=s.seq WHERE "+" OR ".join(f"s.{x} IS NOT e.{x}" for x in cols)+")"
    samples={old:[],new:[]}
    for sql in [old,new,new,old]*3:
        t=time.perf_counter()
        assert c.execute(sql).fetchone()[0]==1
        samples[sql].append((time.perf_counter()-t)*1000)
    print([round(statistics.median(v),2) for v in samples.values()])
    c.execute("UPDATE staged_events SET request_key='late' WHERE seq=3000")
    print([c.execute(sql).fetchone()[0] for sql in samples])
```

Шесть замеров на вариант. Изменение NULL в request_key отвергли оба (0, 0). До переноса надо защититься от расхождения схем при смене транзакции.

**Измерено.** Медианы проверки 3000 строк: EXCEPT 154,95 мс, LEFT JOIN 28,54 мс.
