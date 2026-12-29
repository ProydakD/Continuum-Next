"""Разделы решения: условная машинная часть и отдельно маркированные обсуждения после открытия."""
from collections import Counter
import json
from pathlib import Path
from facts import CHAIN, K, RISK, check, digest, filehash, load, parse, rows, uniq
from stats import BOUNDS, MAIN, CONDITIONS, div, pp, sub
from book import packet
from narrative import NAMES, TYPES, count, dec, money, num, pc, point, end_point, span, table, amount, fmt_event


def assessed(report):
    return {k:x['accepted'] for k,x in report['latest']['by_arm'].items() if x}


def main_totals(view):
    tab=[]
    allcosts=view['reports'].copy()
    if view.get('terminal'):
        add=view['terminal']
        allcosts['fresh02']=dict(total_incl_research=add['total_incl_research'],sealed=add['sealed'],
                                 awaiting=add['pending'],roles={'probe':add['sealed']})
    for run,r in allcosts.items():
        total=r['total_incl_research']
        c=r['roles']
        tab.append([NAMES[run],r['sealed'],r['awaiting'],c.get('main',0),c.get('probe',0),c.get('rebuild',0),
             num(total['elapsed_ms']['total']/3600000,2),num(total['visible_span_ms']/3600000,2),
             amount(total,'shadow'),count(total['meters']['shadow']['known'],total['n'])])
    return table(['Серия','Закрыто','Осталось','Осн.','Проб','Восст.','Σ ч','Календарь, ч','Экв., $*','Цена* известна'],tab)


def new_controls(view,recipe):
    x=view.get('terminal')
    if not x:
        reason=recipe['omitted'].get('fresh02')
        if not reason:return ''
        return ('## Проверка разброса в конечном состоянии\n\n'
                'Новые задачи для проверки разброса не выдавались: '+reason+' [Условия](reg/fresh.md).')
    totals=[]
    for arm,q in x['by_arm'].items():
        totals.append([arm,count(q['accepted'],q['n']),q['automated'],q['uncertain'],
                       amount(q,'input'),amount(q,'output'),span(q['elapsed_ms']['total']),
                       q['operations']['mem_calls'],amount(q,'shadow')])
    comparisons=[]
    for name,p in x['contrasts'].items():
        if p:
            comparisons.append([name,p['n'],p['win'],p['loss'],p['both'],p['neither'],dec(p['paired_pp'])])
    test=x['assessment']
    if test:
        reading=(f"На тождественных полных состояниях D и U разница {point(test['R'])}, "
                 f"при этом исходы разошлись в {pc(test['same_state_disagreement_pp'])} позиций. "
                 f"Ранняя разница D и D10 на одинаковом состоянии была {end_point(test['initial_H10'])} "
                 f"В новых задачах D−D10 = {point(test['F'])}, U−D10 = {end_point(test['copy_vs_D10'])} ")
        if test['above_disagreement']:
            reading+='Оба разрыва превысили также полную частоту несовпадений.'
        elif test['sign_reproduced']:
            reading+='Предзаданное сравнение знаков и разрывов выдержано, но меньший разрыв не больше частоты несовпадений.'
        else:
            reading+='Предзаданное сочетание знаков и превышения разброса не воспроизвелось.'
    else:
        reading='Полных пар недостаточно для проверки условия воспроизводимости.'
    return '\n\n'.join(['## Проверка разброса в конечном состоянии SQLFluff',
        f"Отдельно закрыто {x['sealed']} из 56 дополнительных назначений. На S200 другой автор подготовил "
        'новую восьмёрку заданий по действующим контрактам. На каждой задаче U и D — два независимых ответа с '
        '**побайтово одинаковой копией полной памяти**, D10 — независимо восстановленные десять шагов. '
        'У всех семи один вход. Эта проверка назначена до раскрытия независимо от знака основного результата. '
        'Её нельзя смешивать с первоначальными пробами или использовать для выбора лучшего из двух ответов D и U.',
        table(['Вариант','Принято','Авто','Прервано','Вход','Выход','Σ с','Память, вызовов','Экв., $*'],totals),
        table(['Пара','n','+','−','Оба ✓','Оба нет','Δ, п.п.'],comparisons),reading,
        'Баланс побед и потерь может скрывать противоположные изменения на разных задачах. '
        'Повтор на одном состоянии не отделяет зависимость от сложности задания и не заменяет свежих S50 и независимых проектов. '
        '[Регистрация](reg/fresh.md) · [контракт и проверка заданий](roles/fresh_p02/README.md) · '
        '[цепочки происхождения](measurements/fresh02/older-than-ten.jsonl) · '
        '[числа и пары](measurements/fresh02/terminal.json) · [техническая разница](fresh/engine.patch.txt).'])


def outcomes(view,files):
    items=[]
    for run in ('hist02','hist05','dev1'):
        r=view['reports'].get(run)
        if not r:continue
        n=r['fully_paired_steps']
        counts=assessed(r)
        values=r['effects']
        recent=max([k for k in K if values['H'][k] is not None],default=None)
        delta=r['latest']['paired']['D-B']['paired_pp']
        items.append([NAMES[run],n]+[counts.get(a,'—') for a in MAIN]+[dec(delta),recent or '—',
                         dec(values['H'].get(recent)),dec(values['M'].get(recent))])
    return table(['Серия','Общих шагов','A ✓','B ✓','C ✓','D ✓','D−B на срезе','Последний k','H(k)','M(k)'],items)


def technical_assessment(root,view):
    header=['Срез','Строк','Полей','Различий','Различий в сводке','Спорных полей','3-й судья, сдач','Остались споры, сдач']
    values=[]
    votes=[]
    for key,panel in view['panels'].items():
        v,j=panel['automatic'],panel['review']
        values.append([key,v['controlled'],num(v['fields'],0),len(v['row_differences']),len(v['summary_differences']),
                       count(j['differing_cells'],j['all_cells']),j['third'],j['undecided_assignments']])
        for item,counts in j['by_field'].items():
            votes.append([key,item]+[counts.get(k,0) for k in ('agree','joint_unknown','third_confirms','disputed')])
    return '\n\n'.join(['## Независимая сверка',
        'Первую автоматическую ведомость фиксировали до сопоставления. Другой проверяющий считал из собственного кода без импорта агрегатора. '
        'Один ряд сверялся по 28 полям, включая время, исход, отпечатки памяти, патч и ресурс. Сводки сопоставлены отдельно. '
        'Затем наложены экспертные оценки. Они не переписывают журнал автоматического судьи.',
        table(header,values),
        'Два слепых оценщика получили одни и те же материалы под случайными псевдонимами. Третий не видел чужих голосов, только список разошедшихся полей. '
        'Два неизвестных — не положительное согласие. Если ни один из двух различных ответов не подтверждён третьим, значение неизвестно. '
        'По характеру действий можно было догадываться о наличии памяти. Независимость исследовательских ролей на одном хосте организационная.',
        table(['Срез','Признак','Согласны','Оба ?','Подтверждён 3-м','Остался спор'],votes),
        'Аудиторские разногласия проверяются в [сводке](evidence/crosschecks.json), исходные мнения, спорные случаи и результат — '
        'в export/review. Ограничения и расхождения рассмотрены отдельно в [разборе после открытия](interpretation/review.md). '
        'Вспомогательные повторные запуски с сохранённым патчем не являются новыми назначениями.'])


def public_checks(files):
    review=parse(files['measurements/hist02/public-followup.json'])
    legend={'control_unknown':'неизвестно','historical_miss':'историческое решение не прошло',
            'separating':'различает','also_passes':'вход уже проходил',
            'retained':'прежнее выполнялось','not_retained_on_input':'не проходило на входе'}
    def outcome(t,a):
        state=t['status'].get(a)
        if state is None:return '—'
        if state in ('unavailable','unstable'):return '?'
        return '✓' if state=='ok' else '×'
    def render(category):
        results=[]
        for t in review['examples']:
            if t['mode']!=category:continue
            base=t['from_step']
            target=str(base) if base==t['step'] else str(base)+' → '+str(t['step'])
            ref=f"[{t['issue']}](https://github.com/sqlfluff/sqlfluff/issues/{t['issue']})"
            results.append([target,ref,t['index']]+[outcome(t,k)for k in ('input','reference',*MAIN)]+
                           [legend[t['qualification']]])
        return table(['Шаг','№','Пример','Вход','Истор.','A','B','C','D','Критерий'],results)
    n=review['sources']
    active=sum(bool(v)for v in review['admitted'].values())
    return '\n\n'.join(['### Соответствует ли оценка публичному обращению',
        f"Независимый автор после закрытия ряда увидел только ссылки на {n} обращений, диалект и при необходимости "
        'настройки линтера. Он не видел исходной проверки, решений, причин выбора строк или чужих оценок. '
        f"Предложены собственные примеры для {active} из {n} жалоб. "
        'Включены все шаги с хотя бы одной отклонённой завершённой работой, два случая отклонения прежнего теста '
        'или его технического сбоя и прямые предки этих шагов. Список отобран после раскрытия. '
        'Современное состояние страницы могло отличаться от первоначального текста. Это проверка смысла, не новая датировка.',
        f"Локально: {review['bindings']} отдельных запусков, {sum(review['executions'].values())} внутренних испытаний. "
        'Обозначения: ✓ — ожидание выполнено во всех трёх испытаниях; × — устойчивое несовпадение; '
        '? — техническая неопределённость; — нет завершённой работы. Тестируется именно патч, в том числе при отказе. '
        '«Истор.» — фактически принятое в проекте изменение разрешённых файлов. «Различает» означает, что выполнен положительный '
        'контроль и отклонён вход. Два примера одного сообщения — не два независимых испытания памяти.',
        render('complaint'),
        '#### Проверка прежнего обращения на позднем срезе',
        'Здесь указан номер ранней жалобы. Для вывода о сохранности должны проходить и поздний вход, и позднее историческое решение.',
        render('preserved'),
        '#### Те же два прежних расхождения по закрытым позициям',
        'Здесь номера относятся к исходным закрытым примерам, а не к примерам независимого автора.',
        render('preserved_primary'),
        'Новые тесты не изменяют ни одну первичную оценку. [Правило](reg/public-cases.md) · '
        '[Ссылки, формулировки и авторские примеры](roles/contract_sql/public.jsonl) · '
        '[Привязки](measurements/hist02/public-followup.json) · [Наблюдения](export/hist02/public-followup.jsonl).'])


def dialect_compatibility(files):
    path='measurements/hist02/dialect-scope.json'
    if path not in files:return ''
    values=parse(files[path])
    summary=values['summary']
    table_rows=[]
    for arm in (*MAIN,'all'):
        cell=summary[arm]
        all_=cell['all']
        accepted=cell['accepted']
        holdout=cell['accepted_outside27']
        table_rows.append([arm if arm!='all'else 'Всего',all_['n'],all_['different'],all_['unknown'],
                           count(accepted['different'],accepted['n']),accepted['unknown'],
                           count(holdout['different'],holdout['n']),holdout['unknown'],
                           count(all_['eligible'],all_['possible']),all_['changed'],all_['uncertain']])
    raw=[parse(row)for row in files['measurements/hist02/dialect-detail.jsonl'].splitlines()]
    differences=[[q['step'],q['arm'],q['id'][:13],int(q['accepted']),
                   ', '.join(k+': '+v for k,v in sorted(q['changed'].items()))] for q in raw if q['changed']]
    parts=['#### Можно ли открыть остальные диалекты после правки?',
        'Только SQLFluff, после открытия случаев. Проверены все завершённые основные сдачи, не только изменения общих модулей. '
        f"Из {values['minimum']}–{values['maximum']} диалектов реестра каждого входа берём те, где исходник и историческое решение "
        'загрузили анализатор и разобрали простой запрос в прямом и обратном порядке. Код участника проверен точно так же. '
        'Иное устойчивое поведение — расхождение. Несовпадение порядков и технический сбой остаются неизвестными, а не отказом по существу.',
        f"Из 800 назначений завершены {values['submitted']}; не запускались: {values['absent']}. "
        f"Состояния проверены в {values['calls']} контейнерах, получено измерений: {values['status'].get('measured',0)}. "
        'Некоторые правки затронули несколько диалектов. Слева — работы (отдельно среди принятых, с исключением целого шага, '
        'который послужил поводом для разбора). Последние три столбца — сочетания работы с диалектом. '
        'В столбце «?» для работ нет доказанного расхождения, но надёжный ответ неполон.',
        table(['Режим','Сдано','Отличий','?','Среди ✓','?','✓ без 27','?','Общих / всех','Отличий','?'],table_rows)]
    if differences:
        parts.append(table(['Шаг','Режим','Первый ID','✓','Диалекты и тип'],differences))
    parts.extend(['init_drop — ошибка повторной регистрации DropTypeStatementSegment при создании анализатора; '
        'init_repeat — другое совпадение имён; init — другое исключение на этом этапе; missing — пропавший диалект. '
        'parse — исключение при разборе; not_clean — не получено чистое дерево с исходным текстом. '
        'Это не общее тестирование реализации диалекта и не новая первичная оценка.',
        '[Условия](reg/dialect-scope.md) · [Сводка]('+path+') · [Поштучная проверка](measurements/hist02/dialect-detail.jsonl) · '
        '[Исходные измерения](export/hist02/dialect-scope.jsonl).'])
    isolated='measurements/hist02/dialect-first.json'
    if isolated in files:
        trial=parse(files[isolated])
        cells=trial['cells']
        changes=[r for r in cells if r['original']!='ok' or r['comparison']!='same']
        parts.append('**Если загружать проблемный диалект первым.** '
            f"Ещё {trial['calls']} отдельных контейнеров, включая вход и эталон. Поведение совпало "
            f"в {trial['stable']} из {len(cells)} сочетаний сдачи и диалекта, в том числе "
            f"воспроизведено отклонений: {trial['reproduced']}. Неопределённых: {trial['unknown']}. "
            'Код init_order уточняет init: при копировании грамматики не найдена точка вставки QUALIFY перед ORDER BY. '
            '[Протокол](reg/dialect-first.md) · [Сводка]('+isolated+') · [Запуски](export/hist02/dialect-first.jsonl).')
        if changes:
            parts.append(table(['Шаг','Режим','Диалект','Вход','Эталон','Первый','Второй','Сверка'],
                [[r['step'],r['arm'],r['dialect'],r['input'],r['reference'],*r['attempts'],r['comparison']]
                 for r in changes]))
    return '\n\n'.join(parts)


def grid_data(files):
    path='measurements/hist02/boundary-grid.json'
    if path not in files:return ''
    grid=parse(files[path])
    values={}
    stages={}
    factors=[]
    for row in grid['results']:
        step=row['step']
        who=row['arm']
        if 'observed'in row:
            stages[step,who]=' / '.join(row['observed'])
            continue
        scores=Counter(row['counts'])
        unknown=scores['unavailable']+scores['unstable']
        entry=count(scores['ok'],sum(scores.values()))
        if unknown:entry+=f' (? {unknown})'
        values[step,who]=entry
        for e in row['effects']:
            if e['gained'] or e['lost'] or e['unknown']:
                factors.append([step,who,e['factor'],e['levels'],e['total'],e['gained'],e['lost'],e['unknown']])
    def wide(details,ks):
        return table(['Шаг','Вход','Истор.','A','B','C','D'],
                     [[s]+[details.get((s,k),'—') for k in ('input','reference',*MAIN)]for s in ks])
    return '\n\n'.join(['#### Граница расхождения: изменяем по одной детали',
       'После просмотра исходов взяты две пары с полными ответами, выбранные для воспроизведения. '
       'На шаге 74 перебраны семь признаков (имена, значения, пробелы, конечный разделитель). '
       'На 167 и 196 — один и тот же тест шага 167: три варианта имён и пять двоичных признаков '
       '(тип, NULL, две пары скобок, разделитель). Блоки в прямом и обратном порядке, по три запуска. '
       'Числитель — сколько строк SQL прошли все повторы. Входы взаимосвязаны, это не новые независимые задачи. '
       'Прочерк — нет законченной работы.',
       wide(values,[74,167,196]),
       'Показаны все признаки со сменой прохождения или неизвестным ответом. Пара отличается только одним признаком. '
       '01 означает от отсутствия к наличию: terminator — конечная точка с запятой, '
       'default_parentheses и update_parentheses — скобки в значении по умолчанию и при обновлении соответственно.',
       table(['Шаг','Вариант','Признак','От→к','Пар','Стало проходить','Перестало','?'],factors),
       'Отдельно — два запуска прежнего примера PostgreSQL на шагах 24 и 27. '
       'finished / ok означает, что выполнены обе технические проверки и разобран пример, '
       'complaint / unexpected — не прошёл сам пример, init — исключение до вызова разбора примера.',
       wide(stages,[24,27]),
       f"Вместе {grid['containers']} контейнеров, {grid['executions']} запусков процессов. "
       '[Фиксация](reg/boundary-grid.md) · [все координаты и переходы]('+path+') · '
       '[хеши входов](export/hist02/boundary-spec.jsonl) · [отдельные испытания](export/hist02/boundary-trials.jsonl).'])


def reading_clues(run,files):
    path=f'measurements/{run}/clues.json'
    if path not in files:return 'Содержательность коротких строк отдельно не оценивалась.'
    stat=parse(files[path])
    observed=stat['observed']
    total=observed['all']['distinct']['n']
    controls=stat['calibration']
    agreement=stat['agreements']
    cells=[]
    for category,label in [('all','Все'),('main','Основные'),('probe','Пробы')]:
        current=observed[category]
        for how,unit in [('distinct','строки'),('delivered','показы')]:
            rec=current[how]
            detail=Counter(rec['detail'])
            meaning=Counter(rec['lesson'])
            cells.append([label+', '+unit,rec['n'],detail['scope'],detail['topic'],detail['case'],detail['unknown'],
                          meaning['stated'],meaning['absent'],meaning['unknown'],rec['explicit_cases']])
    warning='' if stat['calibrated'] else ' Порог самопроверки не достигнут. Оценка ненадёжна.'
    return '\n\n'.join(['#### Что могло подсказать само поле условий у D',
      'Дополнительная оценка: режим recheck, нет текста утверждения и наблюдения, но не менее 32 символов условий '
      'точно совпали с ранее записанными по указанному предку старше десяти задач. '
      f"Собрано {observed['all']['positions']} позиций на {observed['all']['appointments']} назначениях. "
      'Показ — одно уникальное условие в одной такой позиции. Одно и то же условие может повторяться, в том числе в обеих частях опыта.',
      'Два независимых читателя получили очищенные фразы без постановки и ответов. '
      f"Из {total} уникальных строк до согласования они одинаково определили уровень конкретности у {agreement['detail']}, "
      f"наличие явного технического вывода или совета — у {agreement['lesson']}. Расхождения хотя бы по одному полю: "
      f"{stat['disputed_real']}. Два поля проверочных фраз совпали с ключом у первого и второго соответственно "
      f"в {controls[0]}/12 и {controls[1]}/12 случаях. Проверочные фразы исключены из таблицы."+warning,
      table(['Охват','N','Среда','Тема','Частный случай','? тип','Есть вывод','Нет','? вывод','Случай и вывод'],cells),
      'Тип и наличие вывода оценивались раздельно. Точное упоминание условия может сориентировать при поиске, даже когда результат проверки '
      'или способ решения остался неизвестным. Строка не даёт разрешения применять непроверенное утверждение. '
      'Это не измерение того, чему участник поверил и что сделал именно благодаря строке. Короткие строки и другие поля сюда не входят. '
      '[Протокол](reg/clues.md) · [Инструкция](reg/clue-reader.md) · [Связи, метки и подсчёт]('+path+').'])


def combined_evidence(run,files):
    key=f'measurements/{run}/compound-evidence.json'
    if key not in files:return ''
    r=parse(files[key])
    table_rows=[]
    for group in ('all','related'):
        for rec in r['by_group']:
            rows=rec[group]
            selection='Все связи' if group=='all' else 'Без unrelated'
            role='Основные' if rec['role']=='main' else 'Пробы'
            table_rows.append([selection,role,rec['arm'],rows['n'],*rows['low'],rows['high'][-1],
                               rows['accepted_and_complete']])
    return '\n\n'.join(['### Сколько раз прослеживаются все пять звеньев',
        'Дополнение после раскрытия. Считаем только работы с одним размеченным предком старше десяти. '
        'Переходим к следующему столбцу, только если подтверждены **все** предыдущие. '
        '«Проверили» значит, что проверена применимость, а не только запущены тесты. '
        'Последние два звена могут идти в обратном временном порядке. '
        '«Возможно» — верхняя граница полной цепочки, если заменить все неизвестные на «да». '
        'Последний столбец — принятые патчи с **подтверждённой** полной цепочкой, не число побед благодаря памяти.',
        table(['Отбор','Серия','Режим','Всего','Записали','Получили','Рассмотрели','Применили','Проверили',
               'Возможно','И приняли'],table_rows),
        'Несколько задач могут обращаться к одному прошлому случаю. Контроль с общей темой, но другой потребностью, '
        'снят во второй половине таблицы. Опознание строки, ID или даже наличие полезного условия не равно передаче '
        'решающего факта. Различия видимости и подробности работы делают вывод о причинности недоступным. '
        f"[Правило](reg/compound-evidence.md) · [все координаты и границы]({key})."])


def causal_table(run,files):
    key=f'measurements/{run}/transmission.json'
    if key not in files:return ''
    result=parse(files[key])
    covered=[]
    def get(row,name):
        return row.get(name,0)
    for a in MAIN:
        q=result['by_arm'][a]
        covered.append([a,q.get('included',0),q.get('controls',0),
                        sum(q.get(k,0) for k in ('repeat_no_link','repeat_seen')),
                        get(q,'repeat_seen'),get(q,'repeat_positive_seen'),get(q,'stale_seen'),
                        get(q,'stale_positive_seen')])
    reader=result['role']
    return '\n\n'.join(['### Дошла ли до исполнителя причина прежней ошибки',
        f"Дополнительный слепой разбор {result['selected']} основных заданий после первоначального судейства. "
        'Включены все ненулевые и неизвестные отметки повтора, возможности повторить ошибку или применения устаревшего вывода, '
        'а также до четырёх контрольных заданий на вариант. Единица здесь — поздняя сдача, даже если на ней несколько ошибок.',
        table(['Вариант','Отобрано','В т.ч. контроль','Та же ошибка','До неё получена причина','И повтор в основном суде',
               'Использован старый вывод ошибочно','И в основном суде'],covered),
        'В столбцах с «И» требуется совпадение двух положительных признаков на одной сдаче. Совпадение конкретной причины '
        'при нескольких возможных ошибках проверяют по номерам действий. Доступность проверяющему не равна доступности исполнителю. '
        'Передача объяснения не доказывает, что его поняли или что оно вызвало ошибку. Это проверка трактовки, а не переоценка '
        'всей серии. На специально отобранных строках доли риска между вариантами не сравниваются.',
        f"[Свидетельства](roles/{reader}/events.jsonl) · [Номера, ранние и поздние ID]({key}) · "
        '[Ограничения](reg/causal-audit.md).'])


def diagnostic_cut_text(view,files):
    key='measurements/hist05/diagnostic-cut.json'
    if key not in files:return ''
    t=parse(files[key])
    mark=t['stop']
    rows_=[]
    for title,part in [('Прежнее окно',t['prior']),('Весь достигнутый ряд',t['observed'])]:
        eff=part['effects']
        rows_.append([title,part['sealed'],part['main']//4,part['rebuilds'],part['probes'],
                      dec(eff['H']['200']),dec(eff['M']['200']),dec(eff['G']),dec(eff['Q']),dec(eff['L'])])
    amount=t['added_roles']
    return '\n\n'.join(['### Сколько данных дала прежняя граница ESLint',
        f"При остановке в {mark['utc'][:19].replace('T',' ')} UTC сохранён барьер {t['prior']['last']}. "
        'Внешняя граница работы продлена до раскрытия серии. Фиксированный резерв 150 минут на независимую проверку и локальную передачу сохранён. '
        f"После прежней границы по прежним ID добавлено {t['added']}: основных {amount.get('main',0)}, "
        f"восстановлений {amount.get('rebuild',0)}, контрольных {amount.get('probe',0)}. Новых попыток на старые ID нет.",
        table(['Срез','Строк','Основных на вариант','D10 отдельно','Проб','H200','M200','G','Q','L'],rows_),
        'Эффекты приведены в п.п.; отсутствующие полные наборы не заменены нулём. Даже весь ряд здесь диагностический. '
        '[Критерий](reg/diagnostic-cut.md) · [граница и хеши](journal/diagnostic-cut.json) · '
        '[состав и показатели до и после](measurements/hist05/diagnostic-cut.json).'])


def repeat_followup(files):
    audit=parse(files['measurements/hist02/repeat-followup.json'])
    sensitivity=audit['sensitivity']
    variants=[]
    for name in ('H50','H200','M50','M200','G'):
        x=sensitivity[name]
        variants.append([name,point(x['original']),point(x['repeat']),point(x['common']),
                         point(x['lo'])+' … '+point(x['hi'])])
    trials=[]
    for n in ('1','3'):
        for k,title in (('submission','Первые сдачи'),('control','Два эталона')):
            x=audit['followup'][n][k]
            each=x['internal']
            trials.append([n,title,x['total'],x['accepted'],x['no_results'],each.get('ok',0),
                           each.get('timeout',0),sum(v for key,v in each.items() if key not in ('ok','timeout'))])
    return '\n\n'.join(['### Как пять несовпадений меняют оценку роста',
        'У SQLFluff в первом сплошном повторе 50/4 (D и D0) и 50/6 (D, D10 и D0) вместо прохождения дали код '
        '**unstable**: три внутренних результата не совпали. Время от 16 до 17,3 с совместимо с задержкой, но '
        'для того повтора сохранён хеш кода, не все внутренние причины. Объяснять различия исключительно тайм-аутами нельзя.',
        table(['Показатель','Исходно','Полный повтор','Стабильные слоты','Пределы'],variants),
        'В третьей оценке остаются 6 из 8 позиций на S50, где все шесть сохранили исход, и все 8 на S200. '
        'Пределы получаются независимым выбором двоичного результата в пяти несовпавших ячейках, это не доверительный интервал. '
        '**Положительный сдвиг G на повторе целиком возник из-за просадки H50. На S200 выигрыша нет ни в одной версии.**',
        f"На всех 12 сдачах этих двух позиций и четырёх авторских реализациях затем проведено ещё {audit['rechecks']} "
        'проверки. Порядок числа параллельных линий 1, 3, 3, 1. В последних трёх столбцах показаны внутренние попытки, '
        'по три на завершённую проверку. Другие процессы на компьютере не изолировались по времени.',
        table(['Линий','Входы','Проверок','Принято','Без кодов','Успешно','Тайм-аут','Прочее'],trials),
        'Новые прогоны — диагностика, не замена результата ни по последнему ответу, ни по большинству. '
        '[Регламент](reg/repeat-instability.md) · [Все наблюдения](export/hist02/repeat-followup.jsonl) · '
        '[Детализация](measurements/hist02/repeat-followup.json).'])


def same_judge(view):
    audit=[]
    for run,x in view['repeats'].items():
        if x is None:
            audit.append([NAMES[run],'нет полного повтора']+['—']*5)
            continue
        c=x['counts']
        audit.append([NAMES[run],c['compared'],c['evaluated'],c['receipt_only'],c['same'],
                      len(x['differences']),span(x['elapsed_sum_ms'])])
        population=view['terminal'] if run=='fresh02' else view['reports'][run]
        check(c['compared']==population['sealed'] and c['evaluated']+c['receipt_only']==c['compared'],
              'incomplete repeat run')
    return '\n\n'.join(['### Повторяемость исходной автоматической проверки',
        'После запечатывания тот же код заново проверил сохранённые первые сдачи. Новых действий исполнителей не было. '
        'Для завершённой сдачи повторялись тесты, для незавершённой — только проверка статуса и причины. '
        'Совпадение включает явную проверку соответствующих полей, а не времени работы. Число сравнений включает оба случая.',
        table(['Серия','Сверок','С тестами','Только статус','Совпало','Различий','Σ с'],audit),
        'Это дополнительная проверка стабильности на том же хосте, не независимый автор критерия и не новое доказательство полноты тестов. '
        'Секунды контрольных повторов не входят в цену работы участника. [Порядок](reg/operational-retest.md) · '
        '[Квитанции и расхождения](measurements/repeated-tests.json).'])


def dialect_sensitivity(files,accepted,eff):
    """Только SQLFluff: описательный сценарий с ещё одной проверкой, не подмена судьи."""
    path='measurements/hist02/dialect-scope.json'
    if path not in files:return None
    scan=parse(files[path])['summary']
    demerits=[parse(z) for z in files['measurements/hist02/dialect-detail.jsonl'].splitlines()]
    lost=[r for r in demerits if r['accepted'] and r['state']=='different']
    for a in MAIN:
        cell=scan[a]['accepted']
        check(accepted[a]==cell['n'] and not cell['unknown'] and
              sum(r['arm']==a for r in lost)==cell['different'],'dialect scenario not comparable')
    passed={a:scan[a]['accepted']['passed'] for a in MAIN}
    def delta(lo,hi):
        sub=Counter(c['arm'] for c in lost if lo<=c['step']<=hi)
        return 2*(sub['D']-sub['B'])
    return dict(case='hist02',post_hoc=True,changes_verdict=False,
                accepted_and_loadable=passed,flagged_accepted=len(lost),
                Q_pp=(passed['D']-passed['B'])/2,
                L_pp=eff['L']+delta(1,50)-delta(151,200),
                detail=path,single='measurements/hist02/dialect-first.json')


def assess_decision(root,recipe,view,files,workload):
    report=view['reports']['hist02']
    accepted=assessed(report)
    eff=report['effects']
    ev=report['latest']['by_arm']
    one=load(root/'interpretation/owner.json')
    known=sorted(k for k in K if eff['H'][k] is not None)
    pairs=report['latest']['paired']
    cost=report['economy']['comparisons']['B']
    risk={a:ev[a]['risk'] for a in MAIN}
    point=known[-1] if known else None
    h=eff['H'][200]
    m=eff['M'][200]
    g=eff['G']
    pre=eff['H'][10]
    group_eligible=bool(view['inference']['field_projects'])
    check(not group_eligible and not view['inference']['qualifying_study'],'unexpected research population')
    check(report['stage']=='dev' and report['scope']=='individual_case' and all(v['price_per_success'] is None for v in ev.values()),
          'requires different decision rule')
    submitted=Counter(r['state'] for r in view['ledger'])
    registry=Counter(r['role'] for r in view['agents'])
    check(all(k in one and one[k].strip() for k in ('lead','pro','con','mechanism','risk','limits','next')),
          'owner commentary incomplete')
    return dict(program='Continuum 3.0 • Accumulation',base=load(root/'reg/versions.json')['base'],
        product='2.7.4',scope='partial',overall='inconclusive',owner_action='pause_expansion',
        field_status='blocked',release=False,publication=False,owner_hold='untouched',
        planned_field=5400,issued_field=0,balanced_project_count=1,minimum_field_families=3,
        target_field_families=5,appointment_status=submitted,agents=registry,api_spent_usd=0,api_cap_usd=10,
        registration=filehash(root/'reg/registration.md'),prespecified_rule='reg/registration.md',
        evidence=dict(diagnostic=diagnostic_line(view),hist02=dict(fully_paired=report['fully_paired_steps'],accepted=accepted,
                          complete=report['complete'],measured_probe_points=known,latest_control=point,
                          yielded=report['sealed'],pending=report['awaiting'],bounds=report['completion_bounds']),
                      by_series={r:dict(stage=q['stage'],scope=q['scope'],measured=q['sealed'],remaining=q['awaiting'],
                                    quality=assessed(q),effects=q['effects']) for r,q in view['reports'].items()}),
        terminal_repetition=(dict(n=view['terminal']['sealed'],new_positions=True,
                   assessment=view['terminal']['assessment'],part_of_primary=False)
                  if view.get('terminal') else dict(n=0,reason=recipe['omitted'].get('fresh02'))),
        any_memory=dict(status='individual_cases_only',vs_A={k:pairs[k+'-A']['paired_pp'] for k in 'BCD'},
                        M=eff['M'],causal=False),
        accumulation=dict(status='inconclusive',measure='H(200) = D - D10, paired percentage points',
                 H=eff['H'],M200=m,both_positive=None if None in (h,m) else h>0 and m>0,
                 H10_noise_at_least_H200=None if None in (pre,h) else abs(pre)>=h,
                 old_history_distinguished=False,explanation='One family at most; no robust cross-family signal.'),
        growth=dict(status='inconclusive',G=g,L=eff['L'],Q=eff['Q'],H_without_novel=eff['H_without_novel'],
                    G_without_novel=eff['G_without_novel'],noise_at_least_G=None if None in (pre,g) else abs(pre)>=g),
        economics=dict(status='blocked',E=None,full_cost=None,first_break_even=None,sustained_break_even=None,
                  threshold=None,reason='No complete mandatory subscription, operator or setup costs.',
                  physical_metrics='measurements/hist02/metrics.json',conditional_price_at_prefix=cost['shadow'],
                  conditional_limits=cost['shadow_limits'],shadow_worker_usd_floor=view['budget']['shadow_known_lower_bound_usd'],
                  sensitivity='measurements/hist02/thresholds.json'),
        risk=dict(status='not_cleared',late_harm_excluded=False,
                  dialect_sensitivity=dialect_sensitivity(files,accepted,eff),
                  main={a:{k:risk[a][k] for k in ('critical','stale','repeat_errors','reinvestigations','false_refusal')}
                        for a in MAIN},caution=one['risk']),
        alternatives=dict(status='not_ranked_on_full_cost',dominance=None,
                     contrasts=eff['external'],observed_prefix={k:v['paired_pp'] for k,v in pairs.items()}),
        exclusions=view['inference']['exclusions'],limits=one['limits'],role_settings='requested_not_backend_attestation',
        auditable=all(x['automatic']['agreement'] for x in view['panels'].values()),
        next_decision=dict(status='new_measurement_required',proposal=one['next'],power_scenarios=workload['samples']),
        human_commentary=one,post_opening=True)


def separate_decisions(result,view,files):
    """В основной записи оставляем допустимый случай. Остальные не усредняем с ним."""
    blocks={}
    for name in ('hist02','hist05'):
        if name not in view['reports']:
            continue
        r=view['reports'][name]
        eff=r['effects']
        latest=r['latest']
        where=f'measurements/{name}/'
        risk={arm:latest['by_arm'][arm]['risk'] for arm in MAIN}
        limits=parse(files[where+'limits.json'])
        by_arm={}
        for arm in 'ABC':
            group=limits[arm]['latest']['complete_shadow_pairs']
            by_arm[arm]=dict(n=group['n'], D_accepted=group['D']['accepted'],
                             other_accepted=group['X']['accepted'],
                             conditional_percentage=group['percent_difference_per_success'],
                             subset_only=group['n']!=r['fully_paired_steps'])
        ordinal=parse(files[where+'resource-order.json'])['comparisons']
        periods={k:{field:g[field] for field in ('first_assured','stable_assured',
                        'first_exact','stable_exact','first_not_ruled_out','reversals')}
                 for k,g in ordinal.items()}
        probe=Counter(row['status'] for row in view['observations']
                      if row['run']==name and row['role']=='probe')
        blocks[name]=dict(scope=r['scope'],field_eligible=False,complete=r['complete'],
            full_price=None,monetary_break_even=None,conditional_costs=by_arm,ordinal_not_monetary=periods,
            accepted=assessed(r),contract_sensitivity={arm:latest['by_arm'][arm]['strict'] for arm in MAIN},
            risk={arm:{tag:q[tag] for tag in ('critical','stale','repeat_errors','contract_violation',
                                                'reinvestigations','false_refusal')} for arm,q in risk.items()},
            contrasts={k:dict(delta_pp=p['paired_pp'],win=p['win'],loss=p['loss'],
                             both=p['both'],neither=p['neither']) for k,p in latest['paired'].items()},
            probe_status=dict(probe),H=eff['H'],M=eff['M'],G=eff['G'],Q=eff['Q'],L=eff['L'],
            excluded_from_family_inference=True,independent_end_repetition='fresh02' if name=='hist02' else None,
            diagnostics={k:where+k+'.json' for k in ('clues','metadata','transmission','lookup','probe-quality',
                    'secondary','dialect-scope','last-gap','suites','js-public','js-boundaries','compound-evidence')
                         if where+k+'.json' in files})
    if 'hist05' in blocks:
        e=parse(files['measurements/hist05/last-gap.json'])['effects']
        blocks['hist05']['if_D0_unknown_M200']=e['D_vs_empty_if_missing']
        blocks['hist05']['why_not_old']='D10 matched D; D0 had the only timeout; no new blinded ESLint repetition'
        result['evidence']['diagnostic']=diagnostic_line(view)+' Ответ D0 прервался, D10 достиг результата D.'
    result['unpooled_cases']=blocks
    result['primary_case_keys']='H, M, growth, risk.main and economic sensitivities at top level describe hist02 only'
    result['interpretation_only']='No causal attribution. No sufficiency for stopping, simplification, expansion or release.'


def diagnostic_line(view):
    second=view['reports'].get('hist05')
    if not second:
        return 'ESLint здесь не учитывается: 19 пересмотров при минимуме 20.'
    counts=assessed(second)
    n=second['fully_paired_steps']
    scores=', '.join(a+' '+str(counts[a]) for a in MAIN)
    recent=max((k for k in K if second['effects']['H'][k] is not None),default=None)
    probe=('Контрольной восьмёрки нет.' if recent is None else
           f"На S{recent}: D−D10 {point(second['effects']['H'][recent])}, D−D0 {end_point(second['effects']['M'][recent])}")
    return (f"**ESLint, отдельно:** {count(second['sealed'],1080)} назначений. Принято из {n}: {scores}. "
            f"{probe} В основной отбор не вошёл: 19 пересмотров при минимуме 20.")


def owner_both(view, result):
    q,s = (view['reports'][name] for name in ('hist02','hist05'))
    c = result['human_commentary']
    audit = sum(p['automatic']['controlled'] for p in view['panels'].values())
    def numbers(r):
        score = assessed(r)
        return '\u00a0/\u00a0'.join(str(score[a]) for a in MAIN)
    def percent(key):
        return ' и '.join(point(r['effects'][key]) for r in (q,s))
    check(all(r['complete'] and r['fully_paired_steps']==200 and r['sealed']==1080 for r in (q,s)),
          'Нельзя переносить заключение на префикс')
    check(all(r['effects']['H'][k]==0 and r['effects']['G']==0 for r in (q,s) for k in K)
          and s['effects']['M'][200]==12.5 and q['effects']['M'][200]==0,'Другая итоговая картина')
    return '\n\n'.join([
        '# Continuum 3.0 · решение для владельца',
        '**Не расширять внедрение в нынешнем виде.** '+c['lead'],
        'Два отдельных случая по 1 080 назначений. Баланс соблюдён только в SQLFluff: у ESLint 19 пересмотров при минимуме 20. '
        'Для пилота нужны три допустимых проекта, для целевого сравнения — пять.',
        '**1. Помогает ли память?** Вариант без памяти (A) не уступил ни записке Markdown (B), ни MemPalace (C), '
        'ни Continuum Next 2.7.4 (D). Принято из 200 в порядке A / B / C / D: SQLFluff — '
        +numbers(q)+'; ESLint — '+numbers(s)+'.',
        '**2. Помогли ли записи старше десяти задач?** После шага 200 и D, и D10 с последними десятью задачами решили по 8 из 8. '
        'Пустой профиль D0 дал 8 и 7: единственное расхождение — тайм-аут в ESLint после сообщения об ошибке. '
        'Там D10 тоже обошёл D0.',
        '**3. Растёт ли преимущество?** С шага 50 до 200 разрыв D с D10 не изменился. '
        'Разрыв с B в последних 50 против первых 50 изменился на '+percent('L')+' соответственно.',
        '**4. Окупается ли?** Цена подписки на задачу, труд на обслуживание и срок окупаемости неизвестны. '
        'Отдельные расходы API — $0 из $10.',
        '**5. Что передала память?** '+c['mechanism'],
        '**Почему пауза, а не закрытие:** сданы и приняты 479 из 480 контрольных назначений. '
        'Ещё восемь новых задач SQLFluff решили все семь исполнителей на каждой. Это потолок проверки, не доказательство отсутствия эффекта.',
        '**За:** '+c['pro'], '**Против:** '+c['con'], '**Условие пересмотра.** '+c['next'],
        f"Независимо пересчитано назначений: {num(audit,0)}. [Отчёт в браузере](REPORT.html) · [Текст](REPORT.md) · "
        '[Решения](DECISIONS.json) · [Продолжение](RESUME.md).'])


def owner_text(view,conclusion):
    if view['reports'].get('hist05',{}).get('complete'):
        return owner_both(view,conclusion)
    d=conclusion
    h=view['reports']['hist02']
    e=h['effects']
    issued=h['sealed']
    obs=d['evidence']['hist02']
    n=obs['fully_paired']
    counts=obs['accepted']
    count_line=', '.join(a+' '+str(counts[a]) for a in MAIN)
    recent=obs['latest_control']
    primary=h['latest']['by_arm']
    clock=' / '.join(span(primary[a]['elapsed_ms']['per_assignment']) for a in 'BD')
    c=d['human_commentary']
    if not recent:
        stage='Нет ни одной полной восьмёрки.'
    else:
        stage=f"На восьми новых задачах после шага {recent}: D−D10 {point(e['H'][recent])}, D−D0 {end_point(e['M'][recent])}"
    if recent!=200:stage+=' Про S200 вывода нет.'
    growth='От 50-го до 200-го шага разрыв с D10 изменился на '+point(e['G'])+', с B на последних 50 задачах против первых 50 — на '+end_point(e['L'])
    audit=sum(p['automatic']['controlled'] for p in view['panels'].values())
    added=d['owner_time']['added']
    prior=d['owner_time']['previous_sealed']
    qualification=(f" До продления закрыто {num(prior,0)} назначений, за дополнительное время — ещё {added}, включая пробы на 200-м шаге." if added else '')
    text=['# Continuum 3.0 · решение для владельца',
          '**Не расширять внедрение в нынешнем виде.** '+c['lead'],
          f"SQLFluff: {count(issued,1080)} назначений, {n} реальных шагов. Отбор прошёл один проект из пяти требуемых. "
          "Для совместного пилота нужны хотя бы три. Это наблюдение по одному проекту."+qualification,
          f"**1. Помогает ли память?** Принятые первые сдачи из {n}: {count_line}. "
          'A — без истории, B — Markdown, C — MemPalace, D — Continuum Next 2.7.4.',
          '**2. Помогает ли опыт старше десяти задач?** '+stage+' D10 помнит только последние десять задач, D0 начинает с пустым профилем.',
          '**3. Растёт ли преимущество?** '+growth+' Улучшение относительно записки не доказывает пользу старых записей.',
          f"**4. Окупается ли?** Полная цена и срок окупаемости неизвестны. Среднее время на задачу у B / D: {clock} с. "
          'Дополнительная оплата API — $0 из $10. Подписочный ресурс не бесплатен.',
          '**5. Что объясняет результат?** '+c['mechanism'],
          diagnostic_line(view),
          '**За:** '+c['pro']+'\n\n**Против:** '+c['con'],
          '**Условие пересмотра.** '+c['next'],
          f"Независимо пересчитано назначений: {num(audit,0)}. [Отчёт в браузере](REPORT.html) · [Текст](REPORT.md) · [Решения](DECISIONS.json) · [Продолжение](RESUME.md)."]
    return '\n\n'.join(text)


def uncertainty(view):
    results=view['inference']
    case=results['case_only']
    measure=[]
    for name in ('H10','H25','H50','H100','H200','M200','G','Q','L','E'):
        x=case['metrics'][name]
        measure.append([name,dec(x['mean']),dec(x['loo']['p02']),'—','—'])
    return '\n\n'.join(['## Неопределённость и исключение проектов',
        'Допущенных к совместному полю семейств: 0. У отдельного случая одна семья. После исключения SQLFluff не остаётся ни одной. '
        'Удаление любого из остальных кандидатов не меняет этот ряд — они не входили в его оценки. '
        'Присоединять разработку или ESLint ради интервала нельзя. Ни тысяча назначений, ни восемь проб не образуют независимые семейства.',
        table(['Метрика','Только p02','Без p02','Среднее поля','95% по семьям'],measure),
        'План предусматривал 10 000 общих бутстрэп-выборок целых семейств с seed 274200. Для реального сравнения выполнено 0: '
        'при одной семье вырожденный интервал вводит в заблуждение. Положительные знаки большинства и устойчивость исключений не проверяемы. '
        'Процедура полного пересчёта с 10 000 выборок проверена отдельно на пяти синтетических семействах. Пределы в таблицах пар — иная величина, не доверительные интервалы. '
        '[Исходные значения и исключения](measurements/inference.json).'])


def example_text(root,files,view):
    selected=[]
    details=uniq(view['observations'])
    body=['## Разбор расхождений',
          'Ниже — выбор примеров по правилу, подписанному до раскрытия ведомостей. Идентификаторы сокращены; [полные ID, отпечатки и адреса патчей](first-patches.jsonl). '
          'Отбор показывает механизм или неопределённость на конкретной сдаче. Он не меняет общий результат. Все пары перечислены в файлах examples.json.']
    for run in ('hist02','hist05','dev1'):
        if run not in view['reports']:continue
        name='measurements/'+run+'/examples.json'
        candidate=parse(files[name])
        selected.extend(candidate['replay'])
        value=[]
        for k,r in sorted(candidate['selected'].items()):
            if not k.startswith(('cause:','S10:','replay:')):continue
            a,b=(details[r[n]] for n in ('first','second'))
            value.append([k,r['pair'],str(r['step'])+'.'+str(r['slot']),r['stratum'],
                          '/'.join(str(v) for v in r['ok']),str(a['id'][:13])+' · '+str(b['id'][:13]),
                          span(a['elapsed'])+' / '+span(b['elapsed'])])
        body.append('### '+NAMES[run]+f" · [расхождения пар: {len(candidate['all'])}]({name})")
        if value:
            body.append(table(['Подбор','Пара','Шаг.слот','Класс','Успехи','ID','Секунды'],value))
        for sign,label in [(1,'выигрышем'),(-1,'проигрышем')]:
            if not any(r['direction']==sign for r in candidate['replay']):
                body.append('Нет примера с '+label+' D и двумя завершёнными сдачами для повтора.')
        if not candidate['seen_critical_D']:
            body.append('Для D не установлен критический случай; это не доказывает отсутствия риска в неизвестных оценках.')
        else:
            body.append('Все подтверждённые критические D: '+', '.join(z[:13] for z in candidate['seen_critical_D'])+'.')
    if 'measurements/hist02/per-check.json' in files:
        extra=parse(files['measurements/hist02/per-check.json'])
        cells=[]
        for step,block in sorted(extra['by_step'].items(),key=lambda x:int(x[0])):
            def mark(arm):
                if arm not in block['arms']:return '—'
                row=block['arms'][arm]
                return ''.join('✓' if k else '×' for k in row['checks'])+(' отказ' if row['status']=='refused' else '')
            cells.append([step]+[mark(a) for a in MAIN])
        body.extend(['### Две позиции исходной проверки SQLFluff: где именно разошлись ответы',
          'Ретроспективное уточнение по всем шагам, где хотя бы одна **завершённая** сдача не принята. '
          f"Повторены {extra['n']} работ, по три измерения ({extra['trials']} в сумме). Два знака в порядке "
          'условий исходного теста. Проверка двух примеров не равна выполнению всей постановки. '
          'Отказ независимо от знаков в зачёт не идёт. Строк без завершённого ответа здесь нет.',
          table(['Шаг','A','B','C','D'],cells),
          '[Условия](reg/per-check.md) · [штампы двух примеров и первичные ID](measurements/hist02/per-check.json) · '
          '[повторы](export/hist02/per-check.jsonl).'])
    body.extend([public_checks(files),grid_data(files),dialect_compatibility(files)])
    import esl_section
    body.extend(esl_section.sections(files))
    for f in ('cases.md','development.md','review.md'):
        body.append((root/'interpretation'/f).read_text('utf8').strip())
    return selected,'\n\n'.join(body)


def compose(root,recipe,files,view):
    import narrative as m
    power=m.workload(root,view)
    result=assess_decision(root,recipe,view,files,power)
    separate_decisions(result,view,files)
    extra=parse(files['measurements/hist02/owner-window.json'])
    result['owner_time']=dict(previous_sealed=extra['prior']['sealed'],previous_effects=extra['prior']['effects'],
                              added=extra['added'],added_roles=extra['added_roles'],descriptive_only=True,
                              evidence='measurements/hist02/owner-window.json')
    if 'hist05' in view['reports']:
        cal=parse(files['measurements/hist05/diagnostic-cut.json'])
        result['diagnostic_time']=dict(previous_sealed=cal['prior']['sealed'],previous_effects=cal['prior']['effects'],
                                      added=cal['added'],added_roles=cal['added_roles'],descriptive_only=True,
                                      evidence='measurements/hist05/diagnostic-cut.json')
    cases,explanations=example_text(root,files,view)
    overview=owner_text(view,result)
    interpretation=result['human_commentary']
    chapters=['# Окупается ли накопленная память Continuum',
            '**Частичная локальная поставка · CA3-1227 · версия продукта 2.7.4.** [Решение владельцу](OWNER.md) · '
            '[Проверка](RUN.md) · [Возобновление](RESUME.md) · [Ограничения регистрации](reg/registration.md).',
            '## Вывод',
            '**Не расширять внедрение в нынешнем виде.** '+interpretation['lead']+' '+interpretation['limits'],
            outcomes(view,files),
            'Показаны только фактические данные; основные успехи и разницы относятся к указанным срезам, не к пяти независимым проектам. '
            'H и M — разница D с последними десятью и пустым профилем соответственно, в процентных пунктах. У отладочного проекта другой характер задач и бюджет.',
            main_totals(view),interpretation['risk'],
            '**Аргумент за продолжение проверки:** '+interpretation['pro']+'\n\n**Аргумент против масштабирования:** '+interpretation['con'],
            m.design(root,view),m.corpus(view),m.persistence(files)]
    for run in ('hist02','hist05','dev1'):
        if run in view['reports']:
            chapters.append(m.studies(root,view['reports'][run],files))
            if run in ('hist02','hist05'):
                chapters.extend([causal_table(run,files),reading_clues(run,files),combined_evidence(run,files)])
            if run=='hist02':chapters.append(new_controls(view,recipe))
            if run=='hist05':chapters.append(diagnostic_cut_text(view,files))
    chapters.extend([uncertainty(view),technical_assessment(root,view),same_judge(view),repeat_followup(files),explanations,m.engineering(root),m.factorial_result(files),m.continuity_control(files),m.research_scale(power)])
    if recipe['kind']=='delivery':
        import next_measurement
        estimate=next_measurement.projection(view['observations'])
        packet(files,'measurements/next-sensitivity.json',estimate)
        result['next_decision']['sensitivity_screen']=estimate
        chapters.append(next_measurement.explain(estimate))
        chapters.extend(['## Независимое воспроизведение',
            (root/'interpretation/replication.md').read_text('utf8').strip(),
            '[Заключение проверяющего](roles/replication/README.md). Окончательная распаковка проверена отдельно, протокол лежит рядом с ZIP.'])
    else:
        chapters.append('Промежуточный экземпляр для независимой репликации. Не является переданной версией.')
    chapters.extend(['## Границы поставки',
        'Содержатся первые оценки, хеши и локальные относительные адреса первых патчей, количественные проекции видимых действий, независимые мнения, '
        'журнал, методика и код повторного подсчёта. Закрытые базы, профили, полный текст скрытых условий, снимки исходных деревьев, клиентская конфигурация '
        'и приватные рассуждения не приложены. Статистики и решение восстанавливаются автономно. Реальное повторение теста на патче требует исходной лаборатории и Docker. '
        'Точные границы проверки см. [RUN.md](RUN.md). Версия и решение о выпуске продукта не менялись.'])
    packet(files,'measurements/resources.json',power)
    packet(files,'measurements/replay.jsonl',cases)
    packet(files,'OWNER.md',overview)
    packet(files,'REPORT.md','\n\n'.join(chapters))
    packet(files,'DECISIONS.json',result)
