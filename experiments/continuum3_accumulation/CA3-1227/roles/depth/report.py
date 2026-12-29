"""Публикация таблиц по детерминированному пересчёту, без повторного запуска."""
from collections import Counter
import sys
import re
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit

LABELS = {'pointer':'Указатель','paraphrase':'Пересказ','all':'Оба запроса'}
ARM = ('B','C','D','D10','D0')


def frac(v,n):
    return f'{v}/{n}' if n else '—'


def number(x, scale=1, digits=1):
    return f'{x/scale:.{digits}f}'.replace('.',',')


def actions(dist):
    return ' / '.join(str(dist.get(key,0)) for key in ('use','recheck','exclude')) if dist else '—'


def render(folder):
    report,queries,direct,sessions = audit.audit(folder)
    out = []
    def line(s=''):
        out.append(s)
    def table(headers, rows):
        line('| '+' | '.join(headers)+' |')
        line('|'+'|'.join(['---']*len(headers))+'|')
        for row in rows:
            assert len(row)==len(headers)
            line('| '+' | '.join(map(str,row))+' |')
        line()
    def metrics(arm, total):
        return [arm,frac(total['available'], total['n']),frac(total['id'],total['n']),
                frac(total['text'],total['n']),frac(total['stale_text'],total['stale_n']),
                frac(total['applicable'],total['active_n']),actions(total['actions'])]
    headers = ['Режим','Есть в истории','ID','Текст','Текст архивной партии','Актуально','use / recheck / exclude']
    line('# Измерения на одном реестре pytest')
    line()
    line(f"Привязка: SHA-256 исходной фиксации \x60{report['registered']}\x60. "
         f"Сессий {report['sessions']}, физических снимков {report['physical_profiles']}, "
         f"подтверждённых записей {report['distinct_writes']}, "
         f"время серии {number(report['elapsed_s'])} с. Это не число заданий.")
    line()
    line('## Первое чтение: только первые пять')
    line()
    line('Каждый запрос имеет единственную цель. В первых трёх столбцах долей знаменатель — все вопросы строки. '
         'Предпоследние две доли: видимость среди целей архивной партии и применимость среди целей текущей. '
         'Последний столбец — действия только для найденной по ID цели, без пропусков. '
         'В B/C применимость определена внешней сверкой SHA-256, в D* дополнительно нужен use. '
         'A: инструмента нет, все 50 проверок недоступны. Прочерк — нет операции, основания или знаменателя.')
    line()
    for kind in ('pointer','paraphrase','all'):
        line('### '+LABELS[kind])
        line()
        table(headers, [metrics(arm,report['search'][arm]['all'][kind]) for arm in ARM])
    line('## Глубины: попадания по указателю и пересказу')
    line()
    line('Каждая ячейка: ID / полный текст / актуальный текст. Первые две величины из пяти, последняя из двух. '
         'Среди пяти целей три уже в архиве. Противопоставление свежей записи и старой не отделяет возраст от смены выпуска.')
    line()
    for kind in ('pointer','paraphrase'):
        line('### '+LABELS[kind])
        line()
        table(['Режим', *map(str,audit.POINTS)], [[a]+[
              ' / '.join(str(report['search'][a][str(k)][kind][key]) for key in ('id','text','applicable'))
              for k in audit.POINTS] for a in ARM])
    line('### Ранние и свежие цели: глубины 25–200')
    line()
    line('Здесь исключён только первый рубеж: на нём ещё нет целей за пределами последних десяти. '
         'Оба запроса вместе, числа по ID и тексту из всех вопросов своей группы.')
    line()
    for title, predicate in [
          ('Начало (1, 2)',lambda q:q['i']<=2),
          ('Ещё в десятке, уже архив (k−5)',lambda q:q['i']==q['k']-5),
          ('Текущая партия (k−4, k)',lambda q:q['active'])]:
        line('**'+title+'**')
        line()
        table(headers,[metrics(a,audit.hitsum([q for q in queries if q['k']>10 and q['arm']==a and predicate(q)]))
                       for a in ARM])
    line('## Чтение по известному идентификатору, независимо от поиска')
    line()
    line('На последнем снимке проверены все доступные ID или заголовки. Скрытый текст не восстановлен и не учтён как чтение. '
         'У D0 и A ID нет. Нативного статуса в B/C нет.')
    line()
    table(headers,[metrics(a,report['read'][a]['final_by_id']) for a in ARM if a!='D0'])
    line('Повторы на пяти глубинах только по доступным целевым ID. '
         'Нормализованное сравнение учитывает все поля hit в квитанциях, включая SHA-256 текста; отдельная проверка — хеш полного ответа.')
    line()
    repeated=[]
    for arm in ('B','C','D','D10'):
        r=report['read'][arm]['repeat']
        repeated.append([arm,frac(r['stable'],r['n']),frac(r['byte_stable'],r['n']),actions(r['actions'])])
    table(['Режим','Совпал результат','Совпал весь ответ','use / recheck / exclude'],repeated)
    rows=[]
    for a in ('D','D10'):
        for label,check in [
            ('Тот же выпуск при записи',lambda q:q['tag']=='at_write'),
            ('Текущая партия на снимке',lambda q:q['tag']=='by_id' and q['active']),
            ('Архив после смены версии',lambda q:q['tag']=='by_id' and not q['active']),
            ('Смена условия без смены версии',lambda q:q['tag']=='changed_conditions')]:
            s=audit.hitsum([q for q in direct if q['arm']==a and check(q)])
            rows.append([a,label,frac(s['id'],s['n']),frac(s['text'],s['n']),actions(s['actions'])])
    table(['Режим','Контроль','ID','Текст','use / recheck / exclude'],rows)
    line('Здесь единица — обращение к инструменту, не уникальное требование; ID могут повторяться на разных глубинах. '
         'Чтение при записи не входит в отдельный тест поиска. На первом рубеже D10 не записывался повторно.')
    line()
    line('## Физические профили и нагрев')
    line()
    line('Байты файлов перед поиском, включая внутренние журналы, без временного HOME и весов. '
         'D0 до открытия пуст, у A хранилища нет. Снимки не переиспользуются для записи.')
    line()
    table(['Режим',*map(str,audit.POINTS)],[[a]+[report['sizes'][k][a] for k in audit.POINTS] for a in ARM])
    line('Все фазы вместе. Суммы времени в секундах. Подготовка копий, закрытие адаптера и старт отделены от явных вызовов. '
         'Вне суммы остаются сериализация квитанций, описи, контроль, удаление проб и другие накладные расходы.')
    line()
    totals=[]
    for a in ARM:
        m=report['time'][a]
        totals.append([a,m['startup_us']['n'],*[number(m[field]['sum'],1e6,3) for field in
                       ('copy_us','startup_us','calls_us','close_us')],m['request_bytes']['sum'],m['reply_bytes']['sum']])
    table(['Режим','Сессии','Копии, с','Старт, с','Вызовы, с','Закрытие, с','Аргументы, Б','Ответы, Б'],totals)
    line('Явные вызовы по операциям. Медиана / p95 (мс) на вызов; p95 — порядковый квантиль вверх. '
         'Первый и остальные внутри процесса — медианы по соответствующим подгруппам, не профилировка отдельной модели. '
         'Запуск включает проверки протокола и подготовку HOME, не обязательно загрузку модели.')
    line()
    perf=[]
    for a in ARM:
        t=report['time'][a]['startup_us']
        perf.append([a,'Старт',t['n'],number(t['median'],1000,3),number(t['p95'],1000,3),'—','—','—'])
        ops=report['operations'][a]
        for kind in ('store','search','by_id','repeat','binding','at_write','changed_conditions'):
            if kind not in ops:
                continue
            t=ops[kind]['us']
            def latency(suffix):
                part=ops.get(kind+suffix)
                return number(part['us']['median'],1000,3) if part else '—'
            perf.append([a,kind,t['n'],number(t['median'],1000,3),number(t['p95'],1000,3),
                         latency('_first'),latency('_next'),ops[kind]['reply_bytes']['sum']])
    table(['Режим','Операция','n','Медиана','p95','Первая','Остальные','Б ответа, Σ'],perf)
    line('Вызовы и байты относятся к интерфейсу адаптера; транспортные и встроенные служебные действия не считаются отдельными вызовами. '
         'Малые времена B включают только файловый адаптер. Замеры одной машины при параллельной работе, не прогноз задержки и не расчёт цены.')
    return ('\n'.join(out)+'\n').encode()


if __name__=='__main__':
    label=sys.argv[1]
    audit.verify(re.fullmatch('[a-z][a-z0-9]{0,20}',label),'label')
    folder = audit.HERE / label
    out=folder/'METRICS.ru.md'
    audit.publish(out,render(folder))
    print('TABLES OK',audit.sha(out))
