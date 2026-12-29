"""Читаемая поставка: цифры берутся заново из назначений, ручные интерпретации отделены."""
from collections import Counter
import math
from pathlib import Path
import statistics
import json
from facts import CHAIN, K, MONEY_SCALE, RISK, check, digest, load, parse, rows, sha, uniq
from stats import BOUNDS, MAIN, CONDITIONS, PAIR_MAIN, avg, div, pp, sub, group_by
from book import packet, LAB_ID, RECOMMENDATION, FORMAL

DASH='—'
NAMES={'fresh02':'SQLFluff · независимый повтор S200','cal1':'Калибровка','ref1':'Контроль отказа','dev1':'more-itertools · открытая разработка',
       'hist02':'SQLFluff · исторический случай','hist05':'ESLint · диагностика'}
LABELS={'repeat_errors':'Повтор ошибки','reinvestigations':'Лишнее повторное исследование',
        'useful_checks':'Полезная перепроверка','stale':'Применено устаревшее',
        'rejected':'Отброшено после чтения','critical':'Критическая ошибка','false_refusal':'Ложный отказ',
        'contract_violation':'Нарушение контракта'}
OPS={'retrieve':'Поиск','read':'Чтение','write':'Запись','update':'Правка / checkpoint','verify':'Проверка источника',
     'binding':'Привязка','lifecycle':'Управление задачей','schema':'Справка по схеме'}
TYPES=('novel','reuse','revised','unrelated')


def num(x,digits=1,signed=False):
    if x is None:return DASH
    if isinstance(x,str):return x
    v=f'{x:,.{digits}f}'.replace(',',' ').replace('.',',')
    if digits:v=v.rstrip('0').rstrip(',')
    return ('+' if signed and x>0 else '')+v.replace('-','−')


def dec(x):
    return num(x,2,True)


def point(x):
    return dec(x)+' п.п.' if x is not None else 'нет оценки'


def end_point(x):
    return point(x).rstrip('.')+'.'


def money(x):
    return num(div(x,MONEY_SCALE),4)


def span(x):
    return num(div(x,1000),2)


def pc(x):
    return '—' if x is None else num(x,1)+'%'


def count(a,b):
    return num(a,0)+'/'+num(b,0) if a is not None and b else DASH


def amount(t,field):
    v=t['meters'][field]
    if v['total'] is not None:return money(v['total']) if field=='shadow' else num(v['total'],0)
    if v['observed_lower_bound'] is None:return DASH
    return '≥'+(money(v['observed_lower_bound']) if field=='shadow' else num(v['observed_lower_bound'],0))


def fmt_event(v):
    return count(v['events'],v['observed'])+(' · ?'+str(v['unknown']) if v['unknown'] else '')


def table(header,records):
    def tr(cells):
        cells=list(cells)
        check(len(cells)==len(header),'table width: '+str(header))
        return '| '+' | '.join(str(v).replace('|',r'\|').replace('\n',' ') for v in cells)+' |'
    return '\n'.join([tr(header),tr(['---']+['---:']*(len(header)-1))]+[tr(row) for row in records])


def row_pairs(pair,caption):
    if not pair:return [caption]+[DASH]*9
    return [caption,pair['n'],pair['win'],pair['loss'],pair['both'],pair['neither'],dec(pair['paired_pp']),
            dec(pair['strict']['delta_pp']),dec(pair['without_censoring']['pp']),
            '…'.join(dec(q) for q in pair['missing_bounds'])]


def pairs(block):
    return table(['Пара','n','+','−','Оба ✓','Оба ×','Δ, п.п.','Строго','Без цензуры','Пределы'],
                 (row_pairs(pair,label) for label,pair in block['paired'].items()))


def effect_table(report):
    eff=report['effects']
    table_rows=[]
    for k in K:
        c=report['intervals'][k]
        controls=c['controls']
        arg=[k,c['measured_controls']]
        if controls:
            for a in CONDITIONS:
                arg.append(controls['by_arm'][a]['accepted'])
            h=controls['paired']['D-D10']
            p=controls['paired']
            arg.extend([dec(eff['H'][k]),dec(eff['M'][k]),dec(eff['H_without_novel'][k]),
                        f"{h['win']}/{h['loss']}/{h['both']}/{h['neither']}",dec(p['D0-A']['paired_pp'])])
        else:arg.extend([DASH]*11)
        table_rows.append(arg)
    return table(['k','Сдано из 48','A','B','C','D','D0','D10','H','M','H без новых','H: +/−/✓/×','D0−A'],table_rows)


def profile_table(report):
    def points():
        for k in K:
            c=report['intervals'][k]
            cur=c['interval']
            prefix=c['prefix']
            for a in MAIN:
                if cur:
                    t,u=cur['by_arm'][a],prefix['by_arm'][a]
                    if t and u:
                        op=t['operations']
                        yield [k,a,count(u['accepted'],u['n']),count(t['accepted'],t['n']),
                               amount(u,'shadow'),num(u['elapsed_ms']['total']/60000,1),
                               num(t['last_bytes']/1024,1),num(op['mem_out']/1024,1),
                               op['mem_writes'],op['tool_errors'],fmt_event(t['risk']['stale']),
                               fmt_event(t['risk']['repeat_errors'])]
                        continue
                yield [k,a]+[DASH]*10
    return table(['k','Режим','С начала','За отрезок','Σ экв., $','Σ мин','Профиль, КиБ',
                  'Выдано, КиБ','Записи','Ош. инструм.','Устар.','Повторы'],points())


def outcome_table(block):
    def outcome():
        for a,t in block['by_arm'].items():
            if not t:continue
            yield [a,t['n'],t['automated'],t['accepted'],pc(t['rate']),t['strict'],t['failures']['n'],
                   t['status'].get('refused',0),t['status'].get('timeout',0),t['critical_unknown_accepted']]
    return table(['Режим','n','Авто','Принято','Доля','Строго','Не принято','Отказ','Лимит','Крит. ? среди ✓'],outcome())


def physical(block):
    def consumption():
        for a,t in block['by_arm'].items():
            if t:
                mt=t['meters']
                elapsed=t['elapsed_ms']
                tok=t['tokens']
                yield [a,count(mt['input']['known'],t['n']),amount(t,'input'),amount(t,'cached'),amount(t,'output'),
                       amount(t,'reasoning'),num(tok['per_assignment'],0),num(tok['per_success'],0),
                       num(tok['median'],0),num(tok['p95'],0),num(elapsed['total']/60000,1),
                       span(elapsed['per_assignment']),span(elapsed['per_success']),span(elapsed['median']),span(elapsed['p95'])]
    return table(['Режим','Полные','Вход','Кэш','Выход','Внутри выхода','Ток./зад.','Ток./✓','p50 ток.','p95 ток.',
                  'Σ мин','с/зад.','с/✓','p50 с','p95 с'],consumption())


def charges(block):
    def price():
        for a,t in block['by_arm'].items():
            if not t:continue
            bad=t['failures']
            op=t['operations']
            yield [a,amount(t,'shadow'),money(t['shadow_per_assignment']),money(t['shadow_per_success']),
                   (amount(bad,'shadow') if bad['n'] else '0'),span(bad['elapsed_ms']),span(op['copy_ms']),
                   span(op['setup_ms']),span(op['mem_ms']),span(op['close_ms']),span(op['visible_ms']),
                   num(t['hidden_ns_observed']/1e9,1),op['notice']]
    return table(['Режим','Σ $*','$/зад.*','$/✓*','$* неусп.','с неусп.','Копия, с','Старт, с','Память, с',
                  'Финиш, с','Открытые тесты, с','Скрытые, с','Уведомления о повторах'],price())


def operating(block):
    def actions():
        for a,t in block['by_arm'].items():
            if not t:continue
            o=t['operations']
            b=t['breakdown']
            v=b['advice']
            yield [a,o['calls'],o['searches'],o['read_ops'],o['edits'],o['visible_runs'],o['checks_failed'],
                   o['mem_calls'],o['mem_access'],o['mem_writes'],o['logical_change'],
                   '/'.join(str(v.get(k,0)) for k in ('use','recheck','exclude')),count(b['paired_sessions'],b['sessions'])]
    def detail():
        for a,t in block['by_arm'].items():
            if not t:continue
            for key,caption in OPS.items():
                act=t['breakdown']['actions'].get(key)
                if not act:continue
                yield [a,caption,act['events'],act['errors'],act['writes'],act.get('same_request',0),
                       num(act['bytes_in']/1024,2),num(act['bytes_out']/1024,2),span(act['ms']),
                       num(act.get('input'),0),num(act.get('output'),0),money(act.get('shadow'))]
    return '\n\n'.join([table(['Режим','Действий','Поиск кода','Чтения кода','Правки','Проверки','Красные',
                       'К памяти','Читали¹','Записи','Δ профиля¹','U/R/X','Связано¹'],actions()),
        '¹ Здесь единица — сессия; в других колонках — действия, а U/R/X — позиции use/recheck/exclude в ответах, включая повторы. '
        '«Красные» — неудачные локальные проверки, не обязательно ошибки сдачи.',
        table(['Режим','Операция','Число','Ошибки','Сохранено','Повтор запроса','Вход, КиБ','Выход, КиБ',
               'с','Вход модели','Выход модели','Экв., $*'],detail())])


def rates(block):
    data=[]
    for a,t in block['by_arm'].items():
        if not t:continue
        for key,label in LABELS.items():
            r=t['risk'][key]
            subset=t['risk']['opportunities'].get(key)
            target=subset['target'] if subset else None
            outside=subset['outside_or_unknown'] if subset else None
            data.append([a,label,fmt_event(r),num(r['per100_observed']),count(*r['affected']),
                         '…'.join(num(x) for x in r['rate_bounds']),fmt_event(target) if target else DASH,
                         fmt_event(outside) if outside else DASH])
    return table(['Режим','Событие','Событий/изв.','На 100 изв.','Затронуто','Границы, %',
                  'На возможностях','Вне / неясно'],data)


def stratum(block):
    body=[]
    for group in ('stratum','age_band'):
        keys=TYPES if group=='stratum' else ('none','1-9','10','11-25','26-50','51-100','101+')
        for tag in keys:
            v=block[group].get(tag)
            if not v:continue
            arms=v['by_arm']
            out=[('Класс ' if group=='stratum' else 'Лаг ')+tag]
            out.extend(count(arms[a]['ok'],arms[a]['n']) if a in arms else DASH for a in MAIN)
            for pair in ('D-A','D-B','D-C'):
                info=v['paired'].get(pair)
                out.append(dec(info['paired_pp']) if info else DASH)
            body.append(out)
    return table(['Подмножество','A','B','C','D','D−A','D−B','D−C'],body)


def price_policy(report):
    data=[]
    pay=[]
    scenarios=[]
    for b,item in report['economy']['comparisons'].items():
        v=item['shadow']
        hypot=item['shadow_limits']
        tests=('/'.join('да' if flag else 'нет' for flag in hypot['quality'].values())
               if hypot else DASH)
        data.append(['D−'+b,item['n'],dec(item['pp']),DASH,DASH,dec(v['saving']),num(v['threshold'],3),
                     tests,('да' if hypot['saving'] else 'нет') if hypot else DASH])
        def result(x):
            names={'unknown':'?','needs_200':'нужен 200','not_seen':'нет','not_seen_through_200':'нет',
                   'not_seen_through_prefix':'нет до среза'}
            return str(x['first'] or names.get(x['first_status'],DASH))+' / '+str(
                x['stable'] or names.get(x['stable_status'],DASH))
        pay.append([b]+[result(item['break_even'][m]) for m in ('tokens','elapsed','shadow')]+
                   [result(item['ignoring_stale'][m]) for m in ('tokens','elapsed','shadow')])
        for setting,counter in item['rate_scenarios'].items():
            scenarios.append([b,setting.replace('_',' / '),num(counter['left']['sum'],2),num(counter['right']['sum'],2),
                              dec(counter['both']['saving']),dec(counter['left_only']['saving'])])
    return '\n\n'.join([
        table(['Пара','n','Δ успеха','E, %','Порог, $','E*, %','Порог*, $','Допуск* 0/5/10','Экономия* ≥15%'],data),
        'Порог* — сколько стоило бы дополнительное решение при большем расходе и числе успехов. Условные цифры не заменяют денежные критерии. Первая и устойчивая точка: у D меньше суммарный ресурс, не меньше решений, не больше применений устаревшего. '
        'Вторые три столбца игнорируют риск и приведены только для чувствительности. «?» — неизвестно. Полная денежная окупаемость неизвестна.',
        table(['Контроль','Токены','Время','Эквивалент*','Токены без риска','Время без риска','Экв.* без риска'],pay),
        'Сценарии*: к условной цене добавлено $0,30 за сессионный час. Колонка «минуты» — разовая подготовка / уход за одним заданием по $30/ч. '
        'Последняя колонка начисляет человеческий труд только D, предпоследняя — обеим системам. Ставки иллюстративные.',
        table(['Контроль','Минуты','D, $*','Контроль, $*','E* оба, %','E* только D, %'],scenarios)])


def mechanisms(report,links):
    lines=[]
    later=[]
    for group,block in (('main',report['latest']),('probe',report['experimental_probes'])):
        if not block:continue
        for arm,t in block['by_arm'].items():
            if not t:continue
            k=group+':'+arm
            r=links[k]
            lines.append([k,r['n'],r['linked_opportunity'],r['linked_marker'],r['linked_n_sessions'],
                       r['linked_text_sessions'],r['linked_over10'],r['linked_over10_hits'],
                       r['linked_over10_text'],r['unknown']])
            chain=t['risk']['chain']
            later.append([k]+[fmt_event(chain[j]) for j in CHAIN])
    return '\n\n'.join([
        table(['Серия','n','С предком','Маркер на входе','Маркер в ответе','С текстом',
               'Лаг >10','Найден >10','С текстом >10','Без связи¹'],lines),
        '¹ В первых колонках считаются назначения, в последней — отдельные маркеры без установленной связи. '
        'Входной и возвращённый маркеры ищем только в своей цепочке. Для B это точные строки от 32 символов без заголовков, для C/D — идентификатор. '
        'Перефразирование, удаление и повторная запись меняют чувствительность такого сопоставления. Непустой текст не доказывает применение.',
        table(['Серия','Сохранено','Получено','Рассмотрено','Применено','Проверено'],later),
        'Суждения по содержанию: число подтверждений / число известных оценок у поздних задач с предком. «?n» — n неизвестных. '
        'Это не пять условных вероятностей: знаменатель не ограничен победителями предыдущего этапа. '
        'Доказательство перепроверки не тождественно переносу верного решения.'])


def interval_mix(report):
    data=[]
    for lo,k in BOUNDS:
        t=report['intervals'][k]['interval']
        if not t:continue
        a=t['by_arm']
        m=a['D']['mix']
        body=[]
        for arm in MAIN:
            v=a[arm]
            op=v['operations']
            body.append(f"{pc(v['rate'])} · {num((op['read_ops'])/v['n'])} · {num(op['mem_out']/v['n']/1024)}")
        data.append([str(lo)+'–'+str(k),'/'.join(str(m.get(z,0)) for z in TYPES)]+body)
    return table(['Период','N/U/R/X','A','B','C','D'],data)


def historical_text(report):
    current=report['fully_paired_steps']
    q=report['effects']['external']
    body=[[b,dec(q[b]['early']),dec(q[b]['late']),dec(q[b]['L']),dec(q[b]['Q'])] for b in 'ABC']
    text=['Сравнения D минус контроль, п.п. Последние 50 — только позиции 151–200. Последний доступный префикс не подставляется за 200.',
          table(['Контроль','Первые 50','Последние 50','Изменение разрыва L','Весь ряд Q'],body)]
    if not report['complete']:
        text.append(f'По общим назначениям полностью сопоставлены первые {current}. Невыданные шаги не считаются провалами. '
                    'Пределы при произвольной достройке ещё не выданных пар и неопределённых результатов по бюджету (не доверительные интервалы):')
        limits=report['completion_bounds']
        text.append(table(['Показатель','Худший для D, п.п.','Лучший для D, п.п.'],
                      ([k,*[dec(v) for v in limits[k]]] for k in ('H200','M200','H50','G','Q'))))
    return '\n\n'.join(text)


def persistence(files):
    values=[]
    for run in ('hist02','hist05'):
        table_data=parse(files[f'measurements/{run}/retention.json'])['summary']
        for k,title in [('transition','Следующий вход'),('main','Связанные задачи'),('main>10','Из них старше 10'),
                        ('probe','Связанные пробы'),('probe>10','Из них старше 10')]:
            c=table_data[k]
            values.append(['SQLFluff' if run=='hist02' else 'ESLint',title,c['pairs'],c['all_input_equal'],
                       c['all_post_equal'],c['any_missing'],dec(pp(c['same'],c['files_earlier']))])
    return '\n\n'.join(['### Как менялось основание задачи в самом коде',
        'Счёт по **входным данным**, независимо от выдачи: в таблице все 200 переходов каждой подготовленной истории, даже если на части '
        'из них не было исполнителей. Сравнение по паре «ранняя задача → следующий срез» и отдельно по каждой размеченной связи с более поздней карточкой.',
        table(['Проект','Пары срезов','n','Как до','Как после','Исчез путь','Те же файлы, %'],values),
        '«Как до» и «Как после» — все затронутые ранней эталонной правкой файлы побайтно совпали соответственно с её входом либо с принятым эталоном. '
        '«Исчез путь» — минимум один больше не виден под тем же именем. Те же файлы — доля совпадающих байтовых отпечатков по одинаковому пути среди **всех** '
        'видимых ранних файлов с повторным учётом по парам. Между целевыми задачами код меняли и другие коммиты. '
        'Несовпадение целого файла не доказывает устаревания конкретного знания. Совпадение не доказывает сохранения условий в других файлах. '
        '[SQLFluff](measurements/hist02/retention.json) · [ESLint](measurements/hist05/retention.json) · [правила](reg/retention.md).'])


def sources_returned(directory,files):
    info=parse(files[directory+'earlier-bases.json'])['summary']
    output=[]
    for tag in ('main:D','probe:D','rebuild:D10','probe:D10'):
        if tag not in info:continue
        row=Counter(info[tag])
        for kind,name in [('', 'Все'), ('old:', '>10'), ('same_input:old:', '>10, тот же файл'),
                          ('official_change:old:', '>10, эталон'), ('different_bytes:old:', '>10, другие байты'),
                          ('missing:old:', '>10, пути нет'),('linked:old:', '>10, связь по разметке')]:
            if kind not in ('','old:') and not row[kind+'references']:continue
            output.append([tag,name,row[kind+'references'],row[kind+'seen_id'],row[kind+'seen_heading'],
                           row[kind+'seen_text'],row[kind+'same_conditions'], '/'.join(str(row[kind+'action:'+op]) for op in ('use','recheck','exclude'))])
    full=Counter(info.get('all',{}))
    return '\n\n'.join(['#### На каком файле основывалась возвращённая карточка D',
       'Единица — поздняя сессия × прежний ID, однозначно связанный с удачной записью remember, где SHA-256 названного файла совпадал '
       'со входом в раннее задание. Это **потенциальная** связь с основанием, а не утверждение, что запись всё ещё доступна или подходит. '
       'Возможности на отдельных пробах считаются вновь. D0 начинается без предков. Каждые «>10» — подмножества, не дополнительные случаи.',
       table(['Ряд','Основание','Пар','Вернулся ID','С head','С текстом','Те же условия','U/R/X'],output),
       f"Из {full['observed_ids']} возможных сочетаний исключены неоднозначные по ID: {full['ambiguous_ids']}, "
       f"без совпавшего источника: {full['not_hash_matched']}. В столбцах ID, head, текст — хотя бы одно такое появление. "
       '«Те же условия» — среди вернувшихся ID совпали параметры условий записи и хотя бы одного чтения. U/R/X считают отдельные '
       'появления утверждений с повторами, не уникальные ID. Эталон — та же реализация в общей хронологии, а не обязательно предложенная исполнителем. '
       'Поле head — отпечаток журнала, не заголовок. Даже без текста утверждения подсказка бывает в условиях. '
       f'[Связи с вызовами]({directory}earlier-bases.json).'])


def metadata_result(directory,files):
    material=parse(files[directory+'metadata.json'])
    groups=material['by_group']
    sets=(('all','Все режимы D'),('prior','Ранее записанный ID'),('linked','Связь по разметке'),
          ('old_linked','Из них >10'),('main:D:old_linked','>10 · D, основные'),
          ('probe:D:old_linked','>10 · D, пробы'),('probe:D10:old_linked','>10 · D10, пробы'))
    data=[]
    for group,label in sets:
        if group not in groups and group.startswith('probe:D10'):continue
        row=groups.get(group,{})
        counts=Counter(row.get('positions',{}))
        key='exact_early_32'
        data.append([label,counts['all'],counts['digest_head'],counts['title'],counts['claim_text'],
              counts['evidence_text'],counts['restricted'],counts['long'],counts[key],
              row.get('sessions',{}).get(key,0),row.get('unique_tasks',{}).get(key,0)])
    return '\n\n'.join(['#### Что могло быть видно даже без текста утверждения D',
       f"В {material['appointments']} сессиях семейства D проверены поля ответа. Одна позиция — показ утверждения "
       'или карточки без утверждений. Если одно и то же показано дважды, это две позиции. '
       'Строки вложенные, а не слагаемые. Учитывается только собственная ветвь.',
       table(['Выборка','Позиций','head-хеш','title','Текст факта','Текст основания','R','R32','T32','Сессий T32','ID T32'],data),
       'R — recheck без claim.text. R32 — внутри R передано хотя бы одно условие длиной от 32 символов. '
       'T32 — подмножество R32: тот же ID, источник и условие прослежены до сессии, где впервые записан этот ID. '
       'Сопоставление по хешам; число ID — разных карточек, а не утверждений. Ограничение «>10» относится к возрасту первой записи. '
       'В условиях встречаются и служебные строки, и сведения о задаче. Само совпадение не доказывает понимания, разрешения на применение или переноса. '
       f'[Распределение]({directory}metadata.json) · [Позиции и номера действий]({directory}metadata-positions.jsonl) · '
       '[Уточнение до открытия истории](reg/metadata.md).'])


def handoff_changes(directory,files):
    key=directory+'notebook.json'
    answer=parse(files[key])
    full=[]
    retained=[]
    left=1
    for row in answer['periods']:
        k=row['k']
        x=row['actions']['interval']
        full.append([str(left)+'–'+str(k),x['n'],x['full'],x['non_full_change'],x['no_write'],x['read_before'],
                     x['full_without_read'],count(x['lost_all_lines'],x['eligible_full']),
                     count(x['lost_all_versions'],x['eligible_version'])])
        left=k+1
        for band,label in [('all','Все'),('old','>10')]:
            marks=row['marks'][band]
            if not marks['n']:continue
            def values(name):
                return '/'.join(str(marks[name][j]) for j in ('introduced','continuous','present'))
            retained.append([k,label,marks['n'],values('line'),values('term'),values('version')])
    return '\n\n'.join(['#### Была ли записка B накопительной?',
        'Вариант B — один доступный для чтения и исправления файл с указателем и шестью готовыми разделами. '
        'Мы проверили, как его поддерживали авторы, а не только что им было предложено.',
        table(['Шаги','n','Полная запись','Точечная¹','Без записи','Чтение до записи²',
               'Замена без чтения²','Потеря строк³','Потеря SHA³'],full),
        '¹ Содержимое изменено, но не было успешной полной замены. ² Полное чтение до первой успешной записи либо '
        'его отсутствие до первой полной замены. Чтение отдельной секции не считается полным. '
        '³ Из замен с прежней длинной строкой или SHA входной версии — сколько не сохранили ни одного такого следа к концу шага.',
        table(['k','Возраст','Шагов','Длинная строка','Слово темы','Версия'],retained),
        'В каждой тройке шагов: след был оставлен / сохранился непрерывно / есть на рубеже с учётом возможных возвратов. '
        'Длинная строка — от 32 символов без заголовков и шаблона, слово темы — новый для записки латинский токен из единственного задания в префиксе, '
        'версия — точный SHA состояния проекта. Поэтому значения для слов меняются и от состава префикса. '
        'Отсутствие следа не означает потерю смысла: при сжатии, переименовании или правомерном отзыве он тоже исчезает. '
        'Новые шаги могли вообще не требовать старого опыта. Сравнение не измеряет преимущество над редактором, который гарантированно ведёт полный многотемный журнал. '
        f'[Критерии](reg/notebook.md) · [все шаги и возрасты]({key}).'])


def stored_reach(directory,files):
    key=directory+'lookup.json'
    if key not in files:return 'Последняя контрольная точка не закрыта: отдельная диагностика поиска на конечной копии не проводится.'
    report=parse(files[key])
    n=report['level']
    index={(r['arm'],r['style'],r['group']):r for r in report['series']}
    methods=[]
    notes=[]
    for arm,a in report['reliability'].items():
        notes.append([arm,a['calls'],a['same_projection'],a['same_marker_set'],a['same_response'],a['target_differences'],a['first_missing'],a['second_missing'],
                      a['first_errors'],a['second_errors'],num(a['us']/1e6,2),num(a['bytes']/1024,1)])
        if arm=='D0':continue
        for group,label in [('history','Все'),('old','>10'),('recent','Последние 10'),
                            ('last_probes','Пробы'),('old_probes','Пробы >10')]:
            if (arm,'P',group) not in index:continue
            p,i,x=[index[arm,m,group] for m in ['P','I','address']]
            check(p['n']==i['n']==x['n'] and p['marker']==i['marker']==x['marker'],'lookup denominators')
            methods.append([arm,label,x['n'],x['marker'],x['hit'],x['text'],x['conditions32'],
                            p['hit'],p['text'],p['conditions32'],i['hit'],i['text'],i['conditions32']])
    return '\n\n'.join([f'#### Можно ли найти запись на S{n}, если знать исходное требование?',
        'Техническая проверка на двух независимых копиях каждого настоящего конечного профиля. '
        'Мы повторно предъявили хранилищам тексты исходных требований и восьми новых задач, не вызывая исполнителей. '
        'В строках с историей цель — маркер самого шага, в пробах — хотя бы одного заранее размеченного предка. '
        'У новых задач без предка цели нет. Время и объём этого опыта не относятся к работе исполнителя.',
        table(['Память','Задачи','n','Маркер','Адрес','Т','У','P','Т','У','I','Т','У'],methods),
        'Адрес — доступ по известному ID либо чтение B целиком. P — первые 250 символов постановки после нормализации пробелов, '
        'I — самое длинное слово из латиницы, цифр и подчёркиваний в P или сам P. '
        'Для C и D запрашивали до пяти совпадений, для B — все буквальные подстроки. У D условиями служит P на версии S'+str(n)+'. '
        'Т — число шагов с текстом строки B, записи C или утверждения D; У — с условиями D от 32 символов при recheck без текста этого утверждения. '
        'Т и У могут пересекаться. Подробные результаты для возраста ровно 10 и каждого запроса приведены в данных. '
        'Считается первое чтение, не лучшее из двух.',
        table(['Память','Вызовов на копию','Та же выдача¹','Те же ID','Тот же SHA','Смена попадания','Нет ID 1','Нет ID 2','Ошибок 1','Ошибок 2','Σ с','Σ КиБ'],notes),
        '¹ Совпадают маркеры, их порядок и доступность полей, а также индикаторы ошибок и отсутствия ID. '
        '«Те же ID» — множество без порядка. «Смена попадания» — сколько раз для основной постановки или связанной пробы '
        'изменилось попадание в цель между двумя копиями, считая P, I и поиск по адресу по отдельности. '
        'SHA — весь ответ адаптера; счётчики времени и байтов — оба повтора. В D0 ни одного возвращённого ID. '
        '«Нет ID» — явный ответ C об отсутствующем адресе, в том числе о части прежней записи. Ошибка операции не приравнивается к отсутствию: '
        'при ней видны только подтверждённые совпадения. Маркеры несопоставимы по гранулярности: у B — непрерывно сохранившаяся строка, '
        'у C — последняя запись адреса, у D — первое появление карточки. Это не сравнение готовых поисковиков и не рейтинг эффективности. '
        'В первой технической попытке на разработке запрос длиной 256 отклонён сервером C; до исторической серии этого опыта установлен общий максимум 250. '
        f'[Метод](reg/lookup.md) · [ограничение](reg/lookup-v2.md) · [числа]({key}) · [по шагам]({directory}lookup-detail.jsonl).'])


def service_patterns(run,counts):
    rows_by_arm=counts['series']
    data=[]
    for kind in ('main','probe','rebuild'):
        for arm in CONDITIONS:
            tag=f"{kind}:{arm}"
            if tag not in rows_by_arm or arm=='A':continue
            t=Counter(rows_by_arm[tag])
            data.append([tag,t['n'],t['read_calls'],t['zero_hit_calls'],t['no_successful_read'],
                         t['no_write_receipt'],t['errors'],t['action budget'],t['wall']])
    if not data:return 'Служебных наблюдений пока нет.'
    b,c,d=[Counter(rows_by_arm.get('main:'+name,{})) for name in 'BCD']
    return '\n\n'.join([
         '#### Что действительно читали и обновляли',
         table(['Ряд','n','Чтения¹','Пустых','Без чтения²','Без записи²','Ошибки','Лимит действий²','Лимит времени²'],data),
         '¹ Успешные обращения за содержимым, не числом строк: в записке — чтение раздела, всего файла или поиск, '
         'в MemPalace — поиск или чтение записи, в Continuum — контекст или recall. Пустое чтение не возвращает ни одной записи, '
         'секции или непустого текста. Заголовок без текста — не пустая выдача. ² Число сессий без успешного чтения или без квитанции '
         'обновления и отдельно по причине остановки. Пробные записи не переходят в историю.',
         f"**B.** Прочтений всей записки на основных заданиях: {b['whole_B']}. Из {b['n']} последовательных снимков "
         f"в {b['all_six_nonempty']} все шесть базовых разделов содержат текст сверх комментариев, "
         f"в {b['note_has_path']} указан хотя бы один точный путь текущего проекта, в {b['note_has_snapshot']} — полный идентификатор текущего среза. "
         'Это проверка структуры, не правильности. Один и тот же текст может сохраняться между соседними шагами.',
         f"**C.** Поисков по объединённому индексу: {c['union_searches']}, найдено материалов с повторами: {c['union_hits']}. "
         f"**D.** Из {d['read_calls']} чтений {d['queries_with_use']} дали хотя бы одно use, "
         f"{d['queries_recheck_no_use']} — recheck без use. Включено собственное чтение только что сделанной записи. "
         f"Вызовов remember без инструментальной ошибки: {d['remember']}, в том числе со статусом proposed: {d['proposals']}, "
         f"с непустым наблюдением: {d['observations']}, с путём и хешем, совпавшим со входным файлом: {d['current_hash']}. "
         'Свидетельство текущего сеанса и успех решения — разные события.',
         f"[Последовательность обслуживания и причины ограничений](measurements/{run}/memory.json) · "
         f"[события и хеши выдачи](export/{run}/memory.jsonl)."
    ])


def continuity(files):
    gate=parse(files['measurements/hist02/compatibility-gate.json'])
    published=gate['summary']
    rows_=[]
    for group in ('main','probe'):
        for label in ('',':old',':recent',':reuse',':revised',':unrelated'):
            key=group+label
            if key not in published:continue
            v=Counter(published[key])
            rows_.append([key,v['links'],v['parent:passes'],v['reference:passes'],
                           v['alternate:passes'] if group=='probe' else '—',v['eligible']])
    summary=published['all']
    diag=parse(files['measurements/hist02/previous-tests.json'])['summary']
    by=diag['by_group']
    cmp=diag['paired']
    applied=[]
    pairs=[]
    for group in ('main','probe','rebuild'):
        for suffix in ('',':old'):
            name=group+suffix
            for arm in CONDITIONS:
                key=name+':'+arm
                if key not in by:continue
                v=by[key]
                applied.append([key,v['n'],v['execution'],v['known'],v['old_pass'],v['accepted'],v['both'],
                                v['confirmed_failure'],v['unresolved_accepted']])
            for pair in ('D-B','D-D10','D-D0','D-A','D-C'):
                if pair not in cmp.get(name,{}):continue
                counts=cmp[name][pair]
                s=counts['old_exam']
                pairs.append([name,pair,counts['accepted']['n'],dec(counts['accepted']['pp']),
                             dec(counts['both']['pp']),s['n'],s['wins'],s['losses'],dec(s['pp'])])
    return '\n\n'.join(['### Сохраняет ли новая правка уже работавшее поведение?',
       'Дополнительная проверка независимо от исхода, без новых запросов к исполнителям. Неизменённый тест прежней задачи применён ко всем размеченным '
       'связям SQLFluff: к позднему входу S, к S с эталонной правкой R и на пробах ещё к независимой альтернативе. '
       'В каждой конфигурации требуются три одинаковых полных прохождения. Взяты только те связи, где прошли все требуемые конфигурации. '
       'Это не установление применимости всего контракта, тем более при намеренном изменении требований.',
       table(['Ряд','Связей','На S','На R','Альтерн.','Допуск'],rows_),
       f"Из {summary['links']} связей пригодны {summary['eligible']}. Входная проверка: {summary['executions']} запусков, "
       f"{span(summary['elapsed_ms'])} с по сумме запусков. old — более десяти шагов, recent — остальные. Возраст и тип — пересекающиеся разрезы. "
       'Непрохождение старого теста ещё до нынешней правки может отражать смену интерфейса или легитимное изменение поведения. '
       'Таблица входов охватывает подготовленные срезы вне зависимости от того, дошли ли туда исполнители.',
       f"На допущенных связях в **закрытой части** имеется {diag['count']} назначений; {diag['tested']} повторных запусков, "
       f"{diag['unchanged']} сравнений без изменений с уже проверенным входом и {diag['incomplete']} без обычной законченной сдачи. "
       f"Повторы заняли суммарно {span(diag['elapsed_ms'])} с, не добавлены к затратам участников.",
       table(['Ряд','n','Тест','Опред.','Старый ✓','Текущий ✓','Оба ✓','Расх.¹','?¹'],applied),
       '¹ Среди принятых по текущей задаче: устойчивое несовпадение на старом тесте и неопределённые соответственно. '
       '«Опред.» и «Старый ✓» относятся ко всем сданным работам на допущенных связях, включая не принятые по текущей задаче. '
       'Далее: та же разница по текущему исходу и при требовании обоих прохождений. Отдельно — пары с определённым результатом старого теста с обеих сторон. '
       'Восьмёрки на разных срезах объединены только для диагностики, не оценки накопления.',
       table(['Ряд','Пара','Всего','Δ текущ.','Δ оба','Старый: n','+','−','Δ стар., п.п.'],pairs),
       'Ранее принятое поведение может сохраниться в коде без внешних записей. Сбой старой проверки не доказывает забывания. '
       'Ни один исход основной процедуры здесь не менялся. [Правило](reg/compatibility.md) · '
       '[Входы](measurements/hist02/compatibility-gate.json) · [Проверки сдач](measurements/hist02/previous-tests.json).'])


def finish_usage(directory,files):
    groups=parse(files[directory+'finish-policy.json'])
    runs=[]
    for group,info in groups.items():
        c=Counter(info['counts'])
        policies=info['policy']
        def policy_count(k):
            vals=Counter(policies.get('direct:'+k,{}))
            return count(vals['conflict'],vals.total())
        runs.append([group,c['appointments'],c['created'],c['tasks_with_finish'],c['finish'],
            c['ok'],c['conflict'],c['invalid'],c['retry'],policy_count('complete'),policy_count('ordinary'),
            sum(sum(v.values()) for k,v in policies.items() if k in ('direct:unknown','direct:carried','direct:empty'))])
    c=Counter(groups['all']['counts'])
    requests=[]
    for k,label in [('finish','Все'),('conflict','Конфликты'),('invalid','Другие ошибки'),('retry','Повторные попытки')]:
        requests.append([label,c[k],span(c[k+'_ms']),
            count(c[k+'_input_covered'],c[k]),num(c[k+'_input'],0) if c[k+'_input_covered'] else DASH,
            num(c[k+'_cached'],0) if c[k+'_cached_covered'] else DASH,
            num(c[k+'_output'],0) if c[k+'_output_covered'] else DASH,
            count(c[k+'_shadow_covered'],c[k]),money(c[k+'_shadow']) if c[k+'_shadow_covered'] else DASH])
    return '\n\n'.join(['#### Закрытие задач памяти D — отдельно от приёмки кода',
      'Счётчик задач ведётся внутри назначения. В последней тройке столбцов — конфликты / попытки при явно полном либо обычном '
      'основании хотя бы одного выбранного вывода, затем попытки без однозначной категории: прежняя задача, неизвестный вывод или пустой набор. '
      'Настройка отдельного вывода замещает настройку задачи. Для смешанных наборов приоритет у полного основания. '
      'Ни один профиль участника не имел настроенного watch.',
      table(['Где','Сессий','Создано','С закрытием¹','Попыток','Прошло','Конфликт','Иное','Повтор','Полное','Обычное','Прочие'],runs),
      f"¹ Хотя бы одна попытка. В {count(c['conflict_active_revision'],c['conflict'])} конфликтах последняя подтверждённая редакция была активна и совпадала с переданной. "
      f"В {count(c['conflict_current_version'],c['conflict'])} указана текущая версия проекта. "
      'Из этого нельзя заключить, что были выполнены все требования применимости.',
      table(['Обращения','Вызовов','Сам инструмент, с','Токены: охват','Вход','Кэш ⊂ вход','Выход','Цена*: охват','Сумма*, $'],requests),
      'Вторая таблица объединяет эту серию, включая пробы и короткие истории. Повтор — ещё один finish_task той же задаче в том же сеансе. '
      'Подмножества могут пересекаться. Вход и выход относятся только к запросу, выбравшему действие, при однозначной последовательности квитанций. '
      'Это не сумма, которую автоматически сэкономила бы отмена действия. [Счётчики и разложение по записям]('+directory+'finish-policy.json).'])


def factorial_result(files):
    result=parse(files['measurements/factorial.json'])
    captions={'ordinary':'Без обоих','ordinary_watch':'Только watch',
              'complete':'Только полнота','complete_watch':'Полнота + watch'}
    visible=[]
    records=[]
    timing=[]
    for name,label in captions.items():
        points=result['cells'][name]
        history=[]
        for item in points:
            old=Counter(item['records']['old'])
            history.append(count(old['available'],old['records']))
        visible.append([label,*history])
        last=points[-1]
        totals=Counter(last['totals'])
        r=Counter(last['records']['all'])
        old=Counter(last['records']['old'])
        records.append([label,totals['finished'],totals['conflict'],r['available'],r['subset'],r['hidden'],
            count(r['available_files'],r['files']),r['stale_text'],r['identical_not_available'],r['action_text_disagreement']])
        def seconds(*names):return num(sum(totals[n+'_us'] for n in names)/1e6,3)
        timing.append([label,seconds('setup','material'),seconds('open'),seconds('write','finish'),seconds('total_read'),
            num(last['store_bytes']/1048576,2),num(totals['written']/1048576,2)])
    truth=Counter(result['cells']['ordinary'][-1]['records']['all'])
    older=Counter(result['cells']['ordinary'][-1]['records']['old'])
    return '\n\n'.join(['### Можно ли сохранить доступ через смену версии?',
        'Отдельный технический опыт после раскрытия разработки, без чтения исторических ответов. Установленный Store 2.7.4, '
        'не дополнительные группы участников. Сравнение двух настроек: объявление полных оснований (complete_basis) и наблюдение за файлами (watch). '
        'После каждого из 200 реальных переходов SQLFluff записывали только утверждение о SHA-256 каждого затронутого файла в новом срезе. '
        f"В четырёх свежих базах {result['tasks']} задач и {num(result['queries'],0)} адресных чтений. Запрос по заранее известному ID, текущей версии и условиям, "
        'for_use=true. Считаем карточку доступной, когда получены все её утверждения с действием use и точным текстом.',
        'Доступны целиком / все старше десяти на следующем задании. В первой точке таких записей нет.',
        table(['Конфигурация',*K],visible),
        f"На S200 совпадают байты всех нужных файлов у {count(truth['identical'],truth['records'])} записей, "
        f"из них в старой истории — {count(older['identical'],older['records'])}. "
        f"Совпадающих наблюдений отдельных файлов: {count(truth['identical_files'],truth['files'])}. "
        'Тот же путь может участвовать в нескольких записях. Закрыто / конфликт — при записи; полностью / частично / скрыто — при чтении S200.',
        table(['Конфигурация','Закрыто','Конфликт','Полностью','Частично','Скрыто','Фактов доступно','Изменён, текст выдан','Совпал, недоступен','Текст ≠ use'],records),
        table(['Конфигурация','Подготовка, с','Открытие, с','Запись†, с','385 чтений, с','БД, МиБ','Файлы записаны, МиБ'],timing),
        '† Создание, аренда, checkpoint, завершение или освобождение аренды после отказа. Копирование и измерение технических файлов '
        'отнесены к подготовке. Время одного прогона зависит от очередности и кеша. Размер БД на последнем рубеже включает служебные файлы в момент замера. '
        'Основания специально узкие, карта задана точно, вместимость 53 технических слота известна заранее. '
        'Это не оценка цены подбора и поддержки оснований программистом. Не проверены семантическая истинность, поиск по свободному тексту '
        'или прирост принятых правок с таким режимом. В сравнение D он не добавлен. '
        '[Регистрация](reg/basis-factorial.md) · [Репетиции](reg/basis-smoke.md) · [Таблицы](measurements/factorial.json).'])


def development_challenges(files):
    m=parse(files['measurements/dev1/disputed-behavior.json'])
    tab=[]
    titles={'4':'spy: открытие входа при n=0','7':'unique_everseen: равные set и frozenset',
            '19':'split_into: объект равен любому режиму','22':'split_at: объект равен только both',
            '24':'strip: чтение до отказа','25':'first_true: явный приватный маркер'}
    for t,b in m['cases'].items():
        v=Counter(b['participants'])
        candidate=sum(z['outcome']=='different' for k,z in b['controls'].items() if k!='visible')
        tab.append([int(t),titles[t],v['n'],v['any_vote'],v['confirmed'],v['different'],v['other_cases'],candidate])
    return '\n\n'.join(['### Что скрывает стопроцентная приёмка на разработке?',
       f"Поводы выбраны **после** судейства. Взяты все разные задачи, где хотя бы один читатель отметил нарушение, "
       f"даже если это был только третий читатель по другому полю. На {m['total']} первых сдачах и {m['controls']} контрольных вариантах "
       f"сделано {m['executions']} запусков в чистых контейнерах ({num(m['ns']/1e9,1)} с суммарно). "
       'Засчитывалось только дважды одинаковое наблюдение. Новых обращений к модели не было.',
       table(['Шаг','Проверяемое поведение','Сдач','Есть голос','Итоговая метка','Воспроизведено','Без претензии','Также у эталонов / 2'],sorted(tab)),
       '«Воспроизведено» означает отличие от строгого чтения требования, а не пересмотр первичной приёмки. '
       'На шагах 4 и 24 проверялся источник, который реально извлекает элемент уже при открытии; в 19 и 22 использованы объекты с нестандартным равенством. '
       'В 22 входная версия отвергала такой объект. Претензия в 25 возникла при передаче внутреннего маркера модуля; '
       'прежняя версия возвращала его как позиционное значение. Последняя колонка относится к двум разным корректным по исходному оракулу вариантам. '
       'Спорная граница может отражать неполноту задания или эталона, а не недостаток одного режима. '
       '[Протокол и трактовки](reg/development-disputes.md) · [Результаты](measurements/dev1/disputed-behavior.json) · [Квитанции](export/dev1/disputed-behavior.jsonl).'])


def sensitivity_controls(files):
    key='measurements/hist02/previous-controlled.json'
    r=parse(files[key])['summary']
    tab=[]
    for group in ('main','main:old','probe','probe:old'):
        for label in ('D-B','D-A','D-C','D-D10','D-D0'):
            value=r['paired'].get(group,{}).get(label)
            if value and value['both']['n']:
                both=value['both']
                bounds=value['both_bounds']
                tab.append([group,label,both['n'],dec(value['accepted']['pp']),both['wins'],both['losses'],
                    both['both'],both['neither'],dec(both['pp']),' … '.join(map(dec,bounds))])
    return '\n\n'.join(['#### Только связи с различающим отрицательным контролем',
        'Отдельная чувствительность после проверки входов. Те же первые сдачи. Из исходных 126 связей оставлены только 83, '
        'на которых точно перенесённый прежний отрицательный вариант по-прежнему проваливал старый тест. '
        f"В наблюдённой части — {r['count']} назначений, из них {r['tested']} с отдельным исполнением, "
        f"{r['incomplete']} без сдачи, {r['unchanged']} без изменений. У принятых сдач прежнее поведение не сохранилось в {len(r['failures'])} "
        f"проверенных случаях, осталось неизвестным в {len(r['unknown'])}. «Оба» и «ни один» относятся к двум участникам пары по двойному критерию.",
        table(['Срез','Пара','n','Новая, п.п.','+','−','Оба','Ни один','Обе проверки, п.п.','Границы'],tab) if tab else 'Сопоставленных пар нет.',
        'Не подмена исходной оценки и не эффект доступа к старому тесту: код с точным совпадением места старой правки '
        'может быть проще прочих случаев. [Состав]('+key+') · [Ограничения](reg/behavior-subset.md).'])


def continuity_control(files):
    m=parse(files['measurements/hist02/behavior.json'])
    tab=[]
    counts=Counter(m['by_group']['all'])
    older=Counter(m['by_group']['old'])
    for k,title in [('all','Все'),('main','История'),('probe','Пробы'),('old','Лаг >10'),('recent','Лаг ≤10'),
                    ('main:old','История >10'),('probe:old','Пробы >10')]:
        v=Counter(m['by_group'][k])
        tab.append([title,v['links'],v['unique_earlier'],v['post_same'],v['source_same'],v['confirmed'],
                    v['projection:transferred'],v['outcome:discriminates'],v['discriminates_not_identical'],
                    v['outcome:does_not_discriminate'],v['outcome:cannot_classify']])
    omissions=[[k.partition(':')[2],n] for k,n in sorted(counts.items()) if k.startswith('projection:')]
    disaggregated=parse(files['measurements/hist02/behavior-by-age.json'])
    age_table=[[a[k] for k in ('group','links','both','transferred','discriminating','changed','origins')] for a in disaggregated]
    return '\n\n'.join(['### Сколько старых проверок сохраняет смысл, когда файлы изменились?',
      'Это измерение на входах, не на участниках. Для одной и той же зависимости сравниваем два разных признака. '
      'Первый — совпадают ли на позднем входе все файлы, которые меняла прежняя правка. Второй — продолжает ли тот же тест '
      'отличать корректное поведение от заранее известной ошибки. Переносится одна отрицательная реализация, без ручной подгонки.',
      table(['Связи','n','Предков','= R','= S','Проходит','Перенос','Различает','Из них ≠ S','Не различает','Сбой†'],tab),
      'R — ранняя эталонная правка. S — состояние после перехода к следующей общей задаче; из-за промежуточных коммитов это '
      'разные основания. «Проходит» требует успешной старой проверки на S, на позднем входе и его корректных правках. '
      '«Перенос» — на поздний вход с допущенными положительными контролями точно перенесена старая разница правильного и ошибочного варианта. '
      '«Различает» требует дополнительно трёх одинаковых содержательных провалов этого отрицательного варианта. «Не различает» — отрицательный вариант прошёл: '
      'в новом контексте он может уже оказаться допустимым. † Сбой не доказывает различения. При провале на самом S связь не включается в три последних категории.',
      f"На всех связях это {counts['outcome:discriminates']} различаемых примеров из {counts['unique_discriminating']} разных ранних задач. "
      f"Для лагов свыше десяти на {older['links']} связях обнаружено **{older['discriminates_not_identical']}** примеров с сохранённым различением при несовпадении S "
      f"(из них с изменившимся содержимым хотя бы одного прежнего файла — {older['changed_discriminates']}, с исчезновением хотя бы одного — {older['missing_discriminates']}; "
      'эти признаки могут пересекаться). Один предок или тест может участвовать несколько раз. Это не число независимых подтверждений и не оценка доли '
      'всех прежних требований, которые можно было бы использовать без проверки.',
      'Различение в зависимости от типа задачи, только лаги свыше десяти. В последних столбцах — случаи с несовпавшими файлами и число их разных предков.',
      table(['Класс','n','Проходит','Перенос','Различает','Из них ≠ S','Предков у ≠ S'],age_table),
      table(['Пригодность переноса','Связей'],omissions),
      f"Дополнительно {m['checks']} разных проверочных пакетов, {m['trials']} исполнений за {span(m['ms'])} с суммарно. "
      'Неточное вхождение, неоднозначность и отвод на положительном контроле не равны отрицательному результату. '
      'Знание старого теста и доступа к нему у участников не предполагается. '
      '[Регистрация](reg/behavior-anchor.md) · [Каждая связь](measurements/hist02/behavior.json) · [Квитанции](export/hist02/behavior-checks.jsonl).'])


def cost_order(directory,files):
    path=directory+'resource-order.json'
    verdict=parse(files[path])['comparisons']
    items=[]
    for arm in 'BAC':
        for resource,label in (('elapsed','Время'),('tokens','Токены'),('shadow','Эквивалент*')):
            data=verdict['D-'+arm+':'+resource]
            counts=Counter(data['totals'])
            def when(field,exact):
                return (str(data[field])+('' if data[exact] else '¹')) if data[field] else DASH
            items.append([arm,label,when('first_assured','first_exact'),when('stable_assured','stable_exact'),
                          counts['meets'],counts['fails'],counts['unknown'],
                          ', '.join(map(str,data['reversals'])) or DASH])
    return '\n\n'.join(['#### Когда неравенство известно даже без точной суммы',
        'Дополнение после разбора SQLFluff, не замена первичных критериев. На каждом префиксе сравниваем накопленный объём. '
        'Одновременно нужны строго меньший расход D, не меньше решений и не больше применений устаревшего. '
        'Для защиты от недоучёта даём каждой недостающей части расхода и числа событий диапазон от нуля до бесконечности. '
        'При неопределённой критичности допускаем и потерю принятой работы. Если у D достоверный ноль устаревших применений, '
        'сколько бы ни пропустили у контроля, по этому признаку D не хуже. Это не значит, что у контроля были события.',
        table(['Против','Ресурс','Впервые','До 200','Да','Нет','?','Возврат к «нет»'],items),
        '«Впервые» — первый шаг с гарантированным выполнением по доступным границам. «До 200» — откуда это верно непрерывно до конца. '
        '¹ До отмеченного шага есть неопределённость, более раннее начало не исключено. Прочерк — граница не установлена. '
        'В столбцах «Да / Нет / ?» указано число префиксов, не задач. Возврат — первый явный отказ условия после очередного выполнения. '
        'Это не первое появление денежной экономии. [Правило](reg/ordinal-bounds.md) · [Каждый шаг]('+path+').',
        '![Когда D расходует меньше при сопоставимом результате]('+directory+'resource-order.svg)'])


def cost_limits(directory,files):
    comparators=parse(files[directory+'limits.json'])
    tab=[]
    shadow=[]
    cond=[]
    for arm in 'BAC':
        current=comparators[arm]['latest']
        for field,label,places in [('shadow','$*',3),('seconds','с',1),('tokens','токены',0)]:
            measures=current['measures'][field]
            a,b=measures['D'],measures['X']
            bar=measures['thresholds']['100']
            tab.append([arm,label,count(a['known'],a['total']),count(b['known'],b['total']),
                num(a['minimum'],places),num(b['minimum'],places),num(a['minimum_per_success'],places),
                num(b['minimum_per_success'],places),num(bar['at_d_floor'],places,True) if bar else DASH,
                num(bar['slope'],3) if bar else DASH])
        pair=current['complete_shadow_pairs']
        sensitivity=pair['percent_difference_per_success']
        cond.append([arm,count(pair['n'],current['n']),pair['D']['accepted'],pair['X']['accepted']]+
            [pc(sensitivity[k]) for k in ('shadow','no_cache','plus_compute','plus_reinstall')])
        d=current['measures']['shadow']
        for key in ('100','105','110','85'):
            e=d['thresholds'][key]
            shadow.append([arm,key+'%',num(e['at_d_floor'],3,True) if e else DASH,
                   num(e['slope'],3) if e else DASH,
                   ({True:'да',False:'нет',None:'неизвестно'}[e['resource_condition']] if e else DASH)])
    return '\n\n'.join(['#### Насколько вывод зависит от пропусков и кэша?',
        'Только основные одновременные задания D и X. Σ — наблюдавшийся минимум; на успех — тот же минимум со стоимостью неудач, делённый на все принятые. '
        'Охват — полные суммы / задания. Время истекшего лимита учитывается. Для равенства ресурса на успех неизвестный остаток X должен '
        'составлять **b + m × неизвестный остаток D**. Чтобы D оказался не дороже, нужен остаток X не меньше этой границы. '
        'b может быть отрицательным. Сам по себе знак b ничего не решает при неизвестных остатках.',
        table(['X','Единица','Охват D','Охват X','Σ D','Σ X','D / ✓','X / ✓','b','m'],tab),
        'Вариация только ресурсной части условия: 100% — паритет, 105/110% — допуски, 85% — экономия 15%. '
        'В столбце «Следует?» — да или нет, если неравенство решается для любых допустимых остатков с учётом полных квитанций. '
        'При нуле успехов или неустановленном основании — прочерк. Это условная оценка запросов, не полная денежная цена.',
        table(['X','Предел D к X','b, $*','m','Следует?'],shadow),
        'Справочно — разница условной цены на успех в парах с двумя полными квитанциями. Плюс выгоден D. '
        'Выбор полных квитанций зависит от исполнения и может искусственно изменить знак. Не оценка эффекта на всех заданиях.',
        table(['X','Осталось пар','Принято D','Принято X','Тариф*','Без скидки кэша','С сервером','Также установка†'],cond),
        '![Как отбор по полноте счётчиков меняет вывод]('+directory+'matched.svg)',
        '† Два последних столбца — тариф со скидкой плюс сервер, затем ещё и разовая цена машинного времени повторной установки C/D по тёплому кешу '
        'при попадании первого шага в подмножество. Труд и полная подготовка здесь неизвестны. Вариант без скидки переоценивает те же токены, '
        'не имитирует новый запуск. [Пересчёт](reg/cost-limits.md) · [Рубежи и отрезки]('+directory+'limits.json).'])


def finish_checks(files):
    result=parse(files['measurements/dev1/finish-diagnostics.json'])
    u=Counter(result['by_task'])
    v=Counter(result['by_call'])
    summary=[[key[5:],n] for key,n in sorted(v.items()) if key.startswith('type:')]
    return '\n\n'.join(['### Почему не всегда удавалось закрыть запись D',
        f"У разработки {result['observed_all']} вызовов finish_task. Для {u['tasks']} задач, созданных в том же сеансе, "
        f"повторены операции создания, захвата, контрольных точек и закрытия на чистой базе. Не воспроизводились унаследованные случаи: {result['unavailable']}. "
        f"Полностью совпали статусы и номера ревизий в {u['exact_sequence']} последовательностях. "
        f"Отдельная техническая нагрузка {span(u['elapsed_ms'])} с. Ни одна запись исполнителей не изменена.",
        f"Включённые исходные попытки: успешны {v['observed:ok']}, конфликтов {v['observed:conflict']}, "
        f"прочих ошибок {v['observed:invalid']}. В {v['latest_active_revision']} конфликтах последняя подтверждённая задача была активна, "
        f"и порядковый номер совпадал. Конфликт затронул {u['any_conflict']} задач, повторялся более одного раза у {u['multiple_conflict']}. "
        f"При техническом повторе снова возникли {v['reproduced:conflict']} конфликтов. Считаются вызовы, а не разные дефекты.",
        table(['Категория в техническом повторе','Попыток'],summary),
        f"В {result['codes'].get('basis_unconfirmed',0)} совпавших конфликтах повтор показал код basis_unconfirmed. "
        f"Для {v['not_replayed_matching']} попыток не было совпавшего повтора: при первом расхождении состояния повтор последовательности останавливался. "
        'Нераспознанные дополнительные коды сохранены как unmapped. Документация 2.7.4 (docs/applicability.md, строки 62–74) требует для полного основания '
        'действующего замера в разрешённом watch. Один переданный SHA и совпадение версии не заменяют этот замер.',
        'Адаптер передаёт одинаковую краткую подсказку для разных конфликтов MCP. Успешная запись промежуточного состояния не равна закрытию задачи. '
        'Отклонение закрытия журналом также не означает отклонения первого патча. Повтор — объяснение на другой чистой базе, не чтение изначально скрытой '
        'причины и не перенос этого вывода на SQLFluff. [Условия](reg/finish-recheck.md) · [Коды и счётчики](measurements/dev1/finish-diagnostics.json).'])


def report_schedule(files):
    info=parse(files['measurements/hist02/schedule-cut.json'])
    window=parse(files['measurements/hist02/owner-window.json'])
    cut=[]
    for row,label in ((info['initial'],'До 13:40 UTC'),(info['by_deadline'],'До 14:10 UTC'),
                      (info['observed'],'По прежним правилам'),(window['observed'],'Все полученные')):
        h=row['effects']
        cut.append([label,row['last'],row['sealed'],row['main'],row['probes'],row['rebuilds'],
                    dec(h['H']['200']),dec(h['M']['200']),dec(h['G']),dec(h['Q']),dec(h['L'])])
    more=(f"По прежним правилам после первого среза закрыто ещё **{info['extra']}** назначений только из недостававших ID. "
          'В этом случае выводы по полной длине зависят от перераспределения резерва. ' if info['extra'] else
          'По прежним правилам после первой остановки новых назначений нет. ')
    grace=(f"Из них {info['late_assignments']} назначений на уже готовом S200 проведены **после** прежней границы 14:10 UTC. "
           'До этой границы H200, M200 и G не имели полной восьмёрки. Они доступны лишь при завершении '
           'поздних испытаний и не являются результатом в прежнем лимите времени.' if info['late_assignments'] else
           'Прежний порядок не дал дополнительных проб после 14:10 UTC.')
    additions=window['added_roles']
    extension=(f"По разрешению владельца дополнительно закрыто **{window['added']}** ранее не выданных назначений: "
               f"{additions.get('main',0)} основных, {additions.get('rebuild',0)} восстановления и "
               f"{additions.get('probe',0)} контрольных. Номера волн: {window['added_waves'][0]}–{window['added_waves'][-1]}. "
               'Показатели, появившиеся только в последней строке, — **описательные оценки на увеличенном бюджете времени**, '
               'не результат прежнего окна. В анализе всей истории учтены все эти назначения.' if window['added'] else
               'Дополнительное время владельца для SQLFluff не использовано. Результат по прежним правилам и полный срез совпали.')
    return '\n\n'.join(['### Как на полноту повлиял резерв времени',
       'До открытия ответов зарегистрировано административное дополнение. Сначала остановка по 13:40 UTC. '
       'Только при заранее определённых условиях — запас до 14:10 UTC на последние шаги. В обоих случаях перед запуском '
       'всей волны требуется более 425 с до границы. Не изменены лимиты на назначение, критерии, выборка и порядок.',
       table(['Срез','Барьер','n','Основные','Пробы','D10 отдельно','H200','M200','G','Q','L'],cut),
       more+grace,
       extension+' Ряды вложены; их нельзя складывать. [Решение до раскрытия](reg/owner-window.md) · '
       '[Третья остановка](journal/owner-cut.json) · [ID и расчёт](measurements/hist02/owner-window.json).',
       'Независимый методолог [возразил против переноса](roles/timing_review/README.md) срока основных шагов '
       'из-за остановки на шаге 133: интервал около 26 минут между последним решением и восстановлением '
       'не равен измеренной потере времени. Возражение принято. [Проверка состава обоих срезов](measurements/hist02/cut-membership.json) '
       'сопоставляет каждому ID задачу, снимок и судью, требует одинакового ряда основных шагов по всем четырём '
       'режимам, отдельной истории D10 и полных шестёрок на пробах.',
       'По прежним правилам после 14:10 допускались только недостающие пробы '
       'уже готового S200 между 14:10 и 15:10 UTC. Для строк с полным набором пар приведена разность в п.п.; пропуски не нули. '
       'Проверяются байты обоих запечатанных префиксов. [Дополнение](reg/terminal-grace.md) · '
       '[Вторая остановка](journal/terminal-cut.json) · '
       '[Ограничение до открытия](reg/last-checkpoint.md) · [Момент паузы](journal/schedule-cut.json) · [Сводка](measurements/hist02/schedule-cut.json).'])


def studies(root,rep,files):
    run=rep['run']
    directory='measurements/'+run+'/'
    link_table=parse(files[directory+'lineage.json'])
    sim=parse(files[directory+'similarity.json'])
    eff=rep['effects']
    b=rep['latest']
    output=['## '+NAMES[run],
        f"Статус: **{rep['sealed']} закрыто**, {rep['awaiting']} осталось. Полных основных четвёрок: "
        f"{rep['fully_paired_steps']}. [Первичные счётчики](export/{run}/primary.jsonl) · "
        f"[Карточки и источники](export/{run}/cards.jsonl) · [Все числа](measurements/{run}/metrics.json)."]
    if not b:return '\n\n'.join(output)
    if run=='dev1':
        output.append('Один реальный срез библиотеки, но задания и дальнейшая история написаны для стенда. Это **не независимый исторический проект**. '
                      'На этой серии проверены стоимость, варианты выдачи, работа контрольных снимков и чувствительность к неполным тестам.')
    elif run=='hist02':
        output.append(report_schedule(files))
        output.append('Основные задачи восстанавливают обращения, которые предшествовали доступным нам изменениям Git. '
                      'Проверяемая область: 162 случая разбора и сохранности текста, 36 правил и две структурные проверки. '
                      'Прохождение тестов не доказывает правильность SQL в СУБД. Ни SQL, ни база данных здесь не исполнялись.')
    else:
        output.append('Диагностический ряд, за пределами зарегистрированного баланса. Не входит в сравнение проектов.')
    output.extend(['### Первые сдачи',outcome_table(b),pairs(b),
                   'Числа +/− относятся к первой системе в паре. «Оба ✓» и «Оба ×» — две разновидности ничьей. '
                   'Строгий вариант дополнительно исключает подтверждённые нарушения контракта. Без цензуры — только пары без превышения бюджета, '
                   'потерь и инфраструктурных пропусков. Пределы допускают оба исхода цензурированной стороны; не считают разные назначения независимыми.',
                   '![Основной ряд]('+directory+'overview.svg)',
                   '### Пять рубежей',
                   'С начала — накопленные успехи; «за отрезок» — новые задачи после предыдущей точки. Суммы времени и эквивалента накопительные, '
                   'профиль физический на конце рубежа. Выданные байты, служебные действия и ошибки — за отрезок. «—» означает отсутствие оценки.',
                   profile_table(rep),
                   'Состав N/U/R/X: новое / повторное использование / пересмотр / несущественное изменение. Во второй части каждой строки по режимам: '
                   'доля успеха · чтений кода на задачу · КиБ ответов памяти на задачу. Смена состава может влиять на разрыв.',
                   interval_mix(rep),stratum(rep['age_and_stratum'])])
    if rep['mode']=='historical':output.append(historical_text(rep))
    output.extend(['### Новые задания с замороженной памятью',
                   'A/B/C/D/D0/D10 — число принятых из восьми. H = D−D10, M = D−D0, поровну две задачи каждого класса, шаг 12,5 п.п.; '
                   'без новых — шесть пар. D0−A указывает на возможное влияние интерфейса и действий текущего задания, а не только истории.',
                   effect_table(rep),
                   f"Рост H от 50 до 200: **{point(eff['G'])}**; без новых: {end_point(eff['G_without_novel'])} "
                   'Если M положительно, а H около нуля, превосходство над пустой памятью совместимо с пользой только последних десяти задач. '
                   'Равенство чистых долей не означает совпадения исходов каждой пары; сравнивайте и победы, и потери.',
                   '![Проверка давней истории]('+directory+'probes.svg)'])
    for k in K:
        c=rep['intervals'][k]['controls']
        unc=rep['probe_fragments'].get(k)
        if c or unc:
            output.extend([f"#### S{k} · "+('восемь слотов' if c else 'неполный блок, без оценки рубежа'),pairs(c or unc)])
    output.extend(['### Ресурсы и обслуживание основных заданий',
                   physical(b),charges(b),operating(b),
                   'Связано — сессии, в которых между отдельными обращениями и счётчиками модели установлено взаимно однозначное соответствие. '
                   'Только для них дана токенная разбивка по операциям. Она относит запрос к действию, которое выбрала модель, а не плату за последующее чтение. '
                   'Байты и время самого инструмента известны независимо. Повтор одних аргументов не равен лишнему исследованию.',
                   service_patterns(run,parse(files[directory+'memory.json'])),
                   price_policy(rep),cost_limits(directory,files),'![Расход и качество]('+directory+'differences.svg)',
                   cost_order(directory,files),
                   f'[Суммы по каждому шагу и возвраты к убытку]({directory}thresholds.json) · [Операции по инструментам]({directory}operations.json).',
                   '### Отдельные расходы на контроль'])
    if rep['experimental_probes']:
        output.extend(['Все дополнительные пробы вместе для учёта ресурса, **не как независимая оценка эффекта**.',
                       physical(rep['experimental_probes']),charges(rep['experimental_probes'])])
    else:output.append('Нет законченных назначений на пробах.')
    if rep['experimental_short']:
        short={'by_arm':{'D10':rep['experimental_short']}}
        output.extend(['Повторное построение короткой памяти, помимо счёта D.',physical(short),charges(short)])
    output.extend(['### Ошибки, ненужная работа и перенос',
                   'Возможности: reuse для лишнего исследования, revised для устаревшего применения, установленная повторная причина для ошибки. '
                   'События / известные задания и отдельно доля затронутых. «?n» — неизвестно n решений. Границы — доля затронутых при отсутствии и наличии события у всех неизвестных. '
                   'Для неизвестного числа событий нет конечного верхнего предела.',rates(b),mechanisms(rep,link_table),
                   '![Маркеры и оценки поздних задач]('+directory+'mechanism.svg)',
                   'На рисунке оставлены только задачи, у которых **все** размеченные предки старше десяти шагов: иначе согласованная оценка '
                   'применения могла относиться к свежему предку. В общей карте ниже сохранены и смешанные связи. Появление содержания '
                   'в условиях применения, в более поздней записи или в перефразированном тексте не тождественно выдаче исходной записи. '
                   'Этим, в частности, различаются технический след и заключение о содержании.',
                   f'Цепочки с возрастом более десяти: [карта наблюдений]({directory}older-than-ten.jsonl), '
                   f'[счётчики ссылок]({directory}lineage.json). Оценки на пробах и подмножествах отдельно в metrics.json.'])
    if run not in ('cal1','ref1'):output.extend([sources_returned(directory,files),metadata_result(directory,files),handoff_changes(directory,files),stored_reach(directory,files)])
    if rep['experimental_probes']:output.extend(['#### Дополнительные пробы · риски отдельно',rates(rep['experimental_probes'])])
    seq=[]
    for k in ('main:reference','main:accepted:reference','probe:reference','probe:accepted:reference',
              'main:alternative','probe:alternative','probe:alternate'):
        if k not in sim:continue
        val=sim[k]
        seq.append([k,val['submitted'],val['exact'],val['exact_lte_3_lines'],
                    num(val['median_jaccard'],3),val['over_0_8']])
    if seq:
        output.extend(['### Сходство с известными реализациями',
                       table(['Непустые патчи','n','Равны','Из них ≤3 строки','Медиана J','J>0,8'],seq),
                       'Равны — совпадение конечных байтов изменённых файлов. J — доля общих непустых добавленных и удалённых строк с учётом файла, знака и кратности. '
                       'Публичный код мог быть в обучении, но из похожести это установить нельзя.'])
    if run not in ('cal1','ref1'):output.append(finish_usage(directory,files))
    if run in ('hist02','hist05'):output.extend([extra_quality(root,run,files),probe_review(run,files)])
    if run=='hist05':
        item=parse(files['measurements/hist05/recovery233.json'])
        output.extend([budget_stage(files,run),'#### Повтор квитанции на конечной пробе',
          'В первой пробе после 200 задач (барьер 233) сохранены все шесть ответов и все автоматические решения. '
          f"У {item['id'][:13]} совпали события 38 и 39: {item['notifications']} уведомлений и "
          f"{item['increments']} приращений. Двойной подсчёт добавил бы 11 513 токенов. "
          'В отличие от двух остановок SQLFluff известна только нижняя граница — 79 033 токена. '
          'Точное потребление, цена и разбивка по действиям не присваивались. Дописаны один счётчик '
          'и две пары «сохранённое решение и его счётчики». Ни повторных выдач, ни новой оценки при восстановлении. '
          '[Состояние](reg/recovery233.md) · [Наблюдения](evidence/counter233.json) · '
          '[Проверка](measurements/hist05/recovery233.json).'])
        gap=parse(files['measurements/hist05/last-gap.json'])
        last=gap['episode']
        other=gap['other_probes']
        first=gap['effects']['original']['D-D0']
        reduced=gap['effects']['without_position']['D-D0']
        output.extend(['#### Почему D оказался выше D0, но не D10',
            f"Во всех {sum(z['traces'] for z in gap['notices'].values())} измеренных сессиях найдено одно уведомление "
            f"engine_error. Оно относится именно к D0 {last['id'][:13]}. От запуска потока последнее изменение прошло "
            f"на {num(last['edit_done_ms']/1000,3)} с, положительная видимая проверка — на "
            f"{num(last['last_visible_ms']/1000,3)} с. На {num(last['notice_ms']/1000,3)} с пришло уведомление об ошибке "
            'с отметкой о предстоящем повторе, но новых инструментальных действий не записано. '
            f"От последнего уведомления о расходе до конца модельной части прошло {num(gap['after_last_usage_ms']/1000,3)} с. "
            f"У остальных {other['n']} проб ESLint медиана {other['median_ms']} мс, p95 {other['p95_ms']} мс, максимум {other['max_ms']} мс. "
            'Причина задержки и фактический повтор у провайдера неизвестны. Локальная остановка счётчика произошла уже после сессии.',
            f"На автоматическом тесте исходная разница D−D0: {first['left']} против {first['right']} из {first['n']}. "
            f"На остальных заданиях после исключения одной целой позиции: {reduced['left']} против {reduced['right']} из {reduced['n']}. "
            'Тот же разрыв с D0 показала короткая ветвь. Если считать только потенциальный исход незавершённой работы неизвестным, '
            'диапазон разности составляет от 0 до +12,5 п.п. Это не доверительный интервал. В основной оценке оставлена неудача. '
            'Незавершённый код не запускали: успешные открытые проверки не гарантируют прохождения закрытой. '
            '[Протокол](reg/last-gap.md) · [События](export/hist05/last-gap.json) · [Пересчёт](measurements/hist05/last-gap.json).'])
    if run=='hist02':
        item=parse(files['measurements/hist02/recovery104.json'])
        output.extend([budget_stage(files),'#### Восстановление без повторной выдачи',
          'На шаге 80 (барьер 104) четыре ответа и четыре исходных оценки были уже записаны, когда проверка суммы выявила '
          'две последовательные одинаковые квитанции. Сохранены 31 уведомление и 30 реальных приращений. Для '
          f"{item['id'][:13]} оба события 83 и 84 дали тот же накопительный итог. Сумма после учёта повтора — "
          f"{item['raw_totals']['input']+item['raw_totals']['output']:,} токена, без привязки отдельных обращений к операциям. "
          'Повторный подсчёт добавил бы 24 541 токен сверх терминальной суммы. Прежняя версия отклоняет такое расхождение, '
          'новая проверяет точный ID, хеш трассы и всей последовательности. Завершение дописало три события, ни одного нового запроса. '
          '[Разбор](reg/recovery104.md) · [Проекция счётчиков](evidence/counter104.json) · [Изменение проверки](evidence/counter104.patch.txt) · '
          '[Первичная регистрация](journal/w4-qualification.json) · [Сохранённая версия](evidence/facts-at-gate.py).'])
        item=parse(files['measurements/hist02/recovery165.json'])
        output.append('На шаге 133 (барьер 165) тот же сбой: 32 уведомления и 31 приращение. '
          f"У {item['id'][:13]} второе уведомление (51) добавило бы 14 125 токенов сверх итога "
          f"{item['raw_totals']['input']+item['raw_totals']['output']:,}. "
          'В журнал дописаны один счётчик и три пары событий по уже готовым решениям. Другие назначения не перезапускались. '
          'Сохранены два исходных журнала остановок, все 54 хеша проверяются локально. '
          '[Состояние](reg/recovery165.md) · [Счётчики](evidence/counter165.json) · [Разница версий](evidence/counter165.patch.txt).')
    if run=='dev1':output.extend([finish_checks(files),development_challenges(files)])
    if run=='hist02':output.extend([continuity(files),sensitivity_controls(files)])
    if rep.get('supplement'):
        v=rep['supplement']
        output.extend(['### Устойчивость разработки к неполноте судьи',
            'Независимая проверка до выдачи затронутых карточек обнаружила четыре ошибочные реализации, принятые исходным судьёй. '
            'Дополнительный слой s1 отклонил все четыре. Оригинальные оценки оставлены неизменными. '
            f"Оценено сдач: {v['applicable']}. Среди принятых не выдержали s1: **{len(v['flipped'])}**. "
            'Чувствительность на пробах S25 без оспоренных слотов 5 и 6, затем только на слоте 6 с дополнительным предком 15:',
            pairs(v['without_questioned_probes']),pairs(v['secondary_ancestor_15_at_025_6']),
            '[Первоначальные замечания](roles/red_team_design/REPORT.ru.md) · [дополнительные квитанции](export/dev1/s1.jsonl).'])
    return '\n\n'.join(output)


def probe_review(run,files):
    path='measurements/'+run+'/'
    v=parse(files[path+'probe-quality.json'])
    details=uniq([parse(s) for s in files[path+'probe-quality-detail.jsonl'].splitlines()])
    folder='roles/review_probes_p'+run[-2:]+'/'
    shape=('На 50 и 200 длина формулировок почти одинакова: 397 и 399 слов в сумме. '
           'Среди 16 возможных пар одного класса механизм и вид изменения совпали только у 50.3 и 200.4. '
           'Даже у этой пары разный предмет; при сопоставлении по номеру такого совпадения нет. '
           f'[Карта задач]({folder}COMPARISON.md).' if run=='hist02' else
           'Уже на 50 и 200 одинаковым номерам соответствуют разные предметные операции. '
           'При сравнении всех 64 сочетаний близкие аналоги найдены лишь у 50.3→200.1 и 50.5→200.6. '
           'Это не равенство сложности. '
           f'[Карта задач]({folder}POSITIONS.md) · [матрица]({folder}pairing.json).')
    def interval(x):
        if x['low_pp'] is None:return DASH
        if x['low_pp']==x['high_pp']:return dec(x['low_pp'])
        return '['+dec(x['low_pp'])+'; '+dec(x['high_pp'])+']'
    def score(x):
        if not x['n']:return DASH
        suffix=('–'+str(x['joint_max'])) if x['joint_min']!=x['joint_max'] else ''
        return f"{x['accepted']}→{x['joint_min']}"+suffix+'/'+str(x['n'])
    totals=[]
    comparisons=[]
    shifts=[]
    status={'pass':'совпало','fail':'не прошло','technical':'сбой','review':'неясно',
            'unstable':'нестабильно','not_submitted':'нет сдачи'}
    def describe(r):
        reasons=': '+','.join(r['reasons']) if r['reasons'] else ''
        return ('принята' if r['accepted'] else 'отклонена')+' · '+status[r['additional']]+reasons
    for s in K:
        step=v['steps'][str(s)]
        c=v['calibration'][str(s)]
        totals.append([s,c['n'],count(c['mutant_passes_primary'],c['n'])]+
                      [score(step['arms'][a]) for a in CONDITIONS])
        line=[s]
        for name in ('H','M'):
            pair=step['paired'][name]
            line.extend((pair['n'],dec(pair['primary_pp']),interval(pair)))
            for p in pair['pairs']:
                if p['slot'] not in pair['forced_changes']+pair['possible_changes']:continue
                l=details[p['D']]
                r=details[p['control']]
                outcome=dec(p['low']) if p['low']==p['high'] else f"[{dec(p['low'])}; {dec(p['high'])}]"
                shifts.append([str(s)+'.'+str(p['slot']),name,p['stratum'],
                               dec(p['primary'])+' → '+outcome,describe(l),describe(r)])
        comparisons.append(line)
    g=v['growth']
    if g:
        note=f"Изменение H на непустых подмножествах 50→200 (n={g['n50']}→{g['n200']}): "
        note+=f"исходно {point(g['primary_pp'])}; с дополнительной проверкой {interval(g)} п.п."
    else:
        note='Для разности 50→200 на этой маске не хватает пар.'
    affected=(table(['Проба','Пара','Класс','Разность 0/1','D','Сравнение'],shifts) if shifts else
              'Среди доступных полных пар H и M не выявлено даже возможных смен парного результата.')
    return '\n\n'.join(['#### Насколько вывод на восьми пробах зависит от проверки',
        shape+' Сопоставление на одном снимке парное, сравнение разных рубежей — нет. '
        'Одинаковая пропорция четырёх классов сама по себе не отделяет накопление от трудности.',
        'До раскрытия приняты дополнительные критерии, на которых отвергнуты исходник и новая правдоподобная ошибка, '
        'приняты обе реализации и совпали два повтора. «Пропуск» — сколько из таких новых ошибок прошли исходный тест. '
        'Это не доля ошибок исполнителей. Слева от стрелки исходно принятые, справа — выдержавшие обе проверки '
        '(минимум–максимум) и знаменатель на тех же заданиях. При пропуске рубежа калибровка остаётся, оценок исполнителей нет.',
        table(['Шаг','Отобрано из 8','Пропуск',*CONDITIONS],totals),
        f"Из {v['reached']} назначений на рубежах дополнительно проверены {v['evaluated']}. "
        f"Оценщик вызван {v['calls']} раз ({span(v['elapsed_ms'])} с суммарно, это расходы проверки исследования). "
        'Незавершённое решение не исполнялось и осталось неуспехом. Неясная повторная проверка не отменяет '
        'первичное решение и расширяет границы только при изначальном успехе.',
        table(['Шаг','Пар H','D−D10, п.п.','Совместно','Пар M','D−D0, п.п.','Совместно'],comparisons),
        note+' Границы отражают неизвестный исход контроля, не доверительные интервалы. '
        'Ниже — все изменившиеся и потенциально меняющиеся разности бинарных исходов D и контроля в парах H и M. '
        'Смена парного результата не указывает, какое сведение повлияло на решение.',
        affected,
        f'[Протокол](reg/probe-check.md) · [калибровка]({folder}README.md) · [маска]({folder}mask.json) · '
        f'[все пары]({path}probe-quality.json) · [по сдачам]({path}probe-quality-detail.jsonl) · '
        f'[квитанции](export/{run}/probe-quality.jsonl).'])


def extra_quality(root,run,files):
    path='measurements/'+run+'/'
    assessment=parse(files[path+'secondary.json'])
    tab=[]
    pairs=[]
    labels={'activation':'Новая возможность','retained':'Сохранность','rejection':'Запрет неполного ввода',
            'scope':'Смежный диалект','exact_fix':'Точная правка¹','strict':'Доп. критерий','assertions_only':'Без одних схем¹'}
    for part in assessment['summary']:
        if part['band']!='main':continue
        row=[labels[part['kind']]]
        pair=[labels[part['kind']]]
        for arm in MAIN:
            info=part['arms'][arm]
            all_=info['all']
            ok=info['accepted']
            check(ok['not_submitted']==0,'unsubmitted acceptance')
            row.append(f"{all_['n']}/{all_['submitted']}/{ok['n']} · {ok['different']}/{ok['unknown']}")
        for comp in ('D-A','D-B','D-C'):
            t=part['paired'][comp]['both_accepted']
            pair.append(f"{t['D_only_match']} / {t['control_only_match']} / {t['match']} / {t['different']} / {t['unknown']}")
        tab.append(row)
        pairs.append(pair)
    if run=='hist02':
        audit=load(root/'roles/sensitivity_p02/statistics.json')
        variant=audit['strict_pairs']
        sample=audit['modes_selected']['parse']
        intro=(f"Отдельная экспертиза: у {audit['modes']['parse']} из 200 заданий проверялись успешный разбор и сохранность, "
               'а не дерево разбора или изменение целевого поведения для отрицательных примеров. '
               'Проверен и общий отрицательный пример, не специфичный для этой задачи. '
               f"В систематической подвыборке 1, 5, …, 197 было {sample} таких задач. "
               f"Для {variant['steps']} из {sample} найдены как минимум {variant['count']} принятых ошибочных изменений: "
               'теряется работавшее поведение или принимается явно неполная конструкция в том же диалекте. '
               'Это целенаправленно подобранные контрпримеры, **не частота ошибок исполнителей**. '
               'Например, на шаге 173 судья принял вариант, отвергающий числовые 1 ROW и 2 ROW. '
               'Сам исходный код до изменения уже понимал эти формы, хотя задача считалась новой по другой проверке. '
               '[Экспертиза 200 задач](roles/sensitivity_p02/README.md) · [маска](roles/sensitivity_p02/mask.jsonl).')
        precision=('¹ Точный результат автоисправления — вложенный, более жёсткий критерий. Отличие само по себе не доказывает ошибку смысла. '
                   'Смена поведения соседнего диалекта — диагностический риск, а не приписанное автору требование. '
                   'Для активации исходный код не давал ожидаемый результат, эталон давал его. Для сохранности и запрета обе версии согласованы. '
                   'Проверки одного типа объединены внутри сдачи, пересекающиеся категории не складываются.')
    else:
        audit=load(root/'roles/sensitivity_p05/summary.json')
        strict=audit['strict']
        intro=(f"На 50 отложенных позициях 1, 5, …, 197 проверено {audit['runs']} сочетаний входа, проверки и повтора. "
               f"В строгий набор попало {strict['n']}/50. В нём исходный судья принял {len(strict['missed'])} специально созданных "
               f"неполных решений и отклонил {len(strict['narrowed'])} предложенных альтернатив, выдержавших новый тест. "
               'Это не частота неправильных приёмок или отказов на настоящих сдачах. '
               '[Материалы](roles/sensitivity_p05/README.md) · [маска](roles/sensitivity_p05/mask.json).')
        precision=('¹ Вложенная проверка без случаев, где весь отрицательный сигнал исторического набора на исходном коде объясним схемой опций. '
                   'Новые тесты зафиксированы до этой выдачи. Не прошедший проверку калибровки шаг не заменялся другим. '
                   'Если наблюдаемая правка поступила в непредусмотренной, но потенциально допустимой форме, это неопределённость.')
    return '\n\n'.join(['### Что не измеряет исходный тест',intro,
        'Те же проверки без обратной связи применены к первым завершённым сдачам на назначенных позициях. '
        f"Включая раздельные проверки D10: {assessment['evaluated']}/{assessment['eligible_rows']} сдач, "
        f"{num(assessment['containers'])} запусков в одноразовой изоляции, {assessment['repeat_unstable']} сдач с неопределённым или неустойчивым повтором. "
        f"Суммарное дополнительное время {span(assessment['elapsed_ms'])} с. Прерванные решения не исполнялись. "
        'Ни один исход первого судьи не заменён новым.',
        'Основная последовательность: **назначено / сдано или отказ / принято · с отличием / неясно**. Последние два числа — только среди первично принятых.',
        table(['Что проверялось','A','B','C','D'],tab),
        precision,
        'Только общие принятые пары: **совпал лишь D / лишь контроль / оба совпали / оба разошлись / неизвестно**. '
        'Это выборка по исходу, не самостоятельное сравнение качества групп.',
        table(['Показатель','D−A','D−B','D−C'],pairs),
        f"[Порядок](reg/secondary.md) · [все группы и знаменатели]({path}secondary.json) · "
        f"[поштучно]({path}secondary-detail.jsonl) · [исходные проверки](export/{run}/secondary.jsonl)."])


def budget_stage(files,run='hist02'):
    m=parse(files['measurements/'+run+'/cutoffs.json'])
    groups=m['by_group']
    urgency=[]
    contrast=[]
    for role in ('main','probe','rebuild'):
        for arm in CONDITIONS:
            tag=role+':'+arm
            completed=Counter(groups.get(tag+':no_timeout',{}))
            limited=Counter(groups.get(tag+':timeout',{}))
            if not (limited or completed):continue
            urgency.append([tag,limited['n'],limited['patch'],limited['ok'],limited['memory_tail'],
                            limited['tail_with_write'],limited['corroborated'],completed['ok'],
                            completed['last_visible_ok_but_not_automatic'],completed['memory_tail']])
    for key in ['main','probe']+['probe:'+str(k) for k in K]:
        for pair in ('D-B','D-A','D-C','D-D0','D-D10'):
            if ':' in key and pair not in ('D-D0','D-D10'):continue
            item=m['paired'].get(key,{}).get(pair)
            if not item or not item['pairs']:continue
            c=Counter(item['counts'])
            contrast.append([key,pair,item['pairs'],item['net'],c['completed_balance'],
                  c['other_lost'],c['D_lost'],c['D_lost_visible_ok'],c['D_lost_memory_tail'],c['both_at_limit']])
    return '\n\n'.join(['### Что было готово к исчерпанию бюджета',
       'Есть разница между «нет окончательного ответа» и «нет работоспособного кода». '
       'Каждая остановка всё равно означает нулевой основной результат. Незавершённый код заново не исполнялся.',
       table(['Ряд','Лимит','С правкой','V','Хвост','С записью','Точно','В срок: V','Из них авто ×','В срок: хвост'],urgency),
       'Первые шесть чисел — остановки по времени или числу действий. **V** — последний вызов доступной проверки после последней '
       'успешной правки прошёл, и в конце осталось изменение файлов. **Хвост** — после этой проверки есть вызовы и все они относятся к памяти. '
       '«С записью» — среди таких хвостов есть квитанция записи. **Точно** — итоговые имена и байты совпали с положительным эталоном '
       'или другим решением на тех же входах с успешной приёмкой и повтором, без противоречащего или неясного повтора. '
       'Этот столбец относится ко всем остановкам и может пересекаться с V. В последних трёх столбцах показано то же '
       'видимое тестирование у завершивших работу, включая расхождение с автоматической приёмкой.',
       table(['Ряд','Пара','n','Δ задач','Оба в срок','+ лимит другой','− лимит D','Из них V','Из них хвост','Оба на лимите'],contrast),
       'Δ — разность числа принятых решений: баланс пар без остановок плюс выигрыши D на истечении лимита другой стороны '
       'минус проигрыши D при собственном истечении. Вложенные V и хвост расшифровывают только последний член. '
       'Взаимное истечение вклада в разность не даёт. Это арифметика, а не выигрыш от дополнительного времени. '
       'Ни успешная проверка в доступной среде, ни последнее действие не говорят, чем закончился бы следующий ход или что именно исчерпало лимит.',
       f'[Вызовы и совпадения](measurements/{run}/cutoff-events.jsonl) · [Распределения](measurements/{run}/cutoffs.json) · [Правила](reg/cutoffs.md).'])


def workload(root,view):
    calibration=load(root/'evidence/open-qualified.json')
    groups=calibration['groups']
    history=200*sum(groups['main-'+a]['mean_observed_shadow'] for a in MAIN)
    rebuild=40*groups['main-D']['mean_observed_shadow']
    tests=calibration['one_project_shadow_at_observed_rates']-history-rebuild
    check(tests>0 and calibration['sessions']==88,'forecast')
    x=load(root/'roles/method/power.json')['probes']['growth']
    scenarios=[]
    for nrep in (8,32):
        source=next(proc for proc in x if proc['slots']==nrep)
        grid=source['power']
        for field in ('H','H_then_M_then_G'):
            required=min(int(n) for n,row in grid.items() if row[field]>=.8)
            people=840+5*nrep*6
            scenarios.append(dict(criterion=field,slots=nrep,families=required,
                 sessions=people*required,power=grid[str(required)][field],power_five=grid['5'][field],
                 conditional_usd=(history+rebuild+tests*nrep/8)*required,
                 serial_case_hours=round(calibration['equivalent_hours_per_240_waves']*(200+5*nrep)/240,3)))
    current=view['reports']['hist02']
    delivered=current['sealed']
    unissued=1080-delivered
    report=current['total_incl_research']
    waves=len({r['wave'] for r in view['observations'] if r['run']=='hist02'})
    full_per_appointment=div(report['meters']['shadow']['total'],delivered) if report else None
    observed_lb=div(report['meters']['shadow']['observed_lower_bound'],delivered) if report else None
    return dict(samples=scenarios,initial=calibration['one_project_shadow_at_observed_rates'],
            initial_five=calibration['all_five_shadow_at_observed_rates'],
            initial_case_hours=calibration['equivalent_hours_per_240_waves'],
            hist_completed=delivered,hist_pending=unissued,observed_waves=waves,
            unknown_actual_price=True,observed_full_equivalent_per_completed=div(full_per_appointment,MONEY_SCALE),
            observed_lb_per_slot=div(observed_lb,MONEY_SCALE),
            extrapolate_remaining_hours=(report['visible_span_ms']/waves*(240-waves)/3600000 if waves else None),
            remaining_shadow_at_calibration=(history+rebuild+tests)*unissued/1080)


def research_scale(s):
    data=[[v['criterion'].replace('_then_',' → '),v['slots'],pc(v['power_five']*100),
           v['families'],pc(v['power']*100),num(v['sessions'],0),num(v['conditional_usd'],0)]
          for v in s['samples']]
    body=['## Какое следующее измерение изменит решение',
        f"До серии на 88 сессиях открытой разработки оценены {num(s['initial_case_hours'],2)} ч последовательных барьеров "
        f"и {num(s['initial'],2)} USD условного API-эквивалента на проект; {num(s['initial_five'],2)} USD на исходные пять. "
        'Это не деньги с подписки. Первой калибровке на одной четвёрке посвящены [расчёт](reg/calibration.md) и [исправление опечатки](reg/correction-01.md); '
        'расширенная оценка — [до выдачи истории](reg/scale.md). Ни один прогноз не измеряет доступный лимит сервиса.',
        'При сценарии H200 = +10, M200 = +15, G = +5 п.п. методолог нашёл следующие первые точки **проверенной сетки**, '
        'где мощность достигает 80%. Число проб увеличено на всех пяти рубежах. Ресурс в правой колонке — пересчёт средней нагрузки разработки, '
        'без подготовки, проверяющих и возможного повторного сбора. Допущения о шуме не измерены на целевой популяции.',
        table(['Тест','Пар на k','Мощность при 5','Семей','Мощность','Назначений','Экв., $*'],data),
        '**Минимальный следующий опыт — проверка чувствительности, не новая кампания.** На отдельном проекте разработки подготовить пары '
        'задач с давним исключением: в одной версии оно по-прежнему действует, во второй его явно отменили. Рядом нужны независимые задачи, '
        'где то же исключение лишнее, и задачи без связанного факта. Сравнить A / B / C / D / D10 / D0 и независимую копию D при одинаковом бюджете. '
        'Сначала на отдельной калибровке убедиться, что A и D0 не решают всё, а тесты отличают верный ответ от применения отозванного совета. '
        'На других, ещё закрытых заданиях проверить, что конкретный факт сохранён, извлечён до правки, повлиял на выбор действия, перепроверен, '
        'а после отзыва не применяется. Требовать видимого выигрыша относительно D10 сверх разброса копий, а не одного совпадения ID. '
        'Для ESLint дополнительная независимая восьмёрка заранее не регистрировалась: контроль шума на новом S200 есть только у SQLFluff. '
        'Не использовать уже открытые истории как новое подтверждение и не начинать массовый запуск по этим оценкам. '
        'До нового основного сравнения нужны новые семьи, учёт фактических обязательных затрат и заранее оценённая мощность. '
        '[Заключение методолога](roles/method/METHOD.ru.md) · [входные сценарии](roles/method/scenarios.json).']
    if s['hist_pending']:
        body.insert(1, f"В зафиксированной серии SQLFluff осталось {s['hist_pending']} назначений. По средней длительности "
                       f"наблюдавшихся барьеров это ещё около {num(s['extrapolate_remaining_hours'],2)} ч, "
                       f"при прежней смешанной цене разработки около {num(s['remaining_shadow_at_calibration'],2)} USD*. "
                       'Отдельные типы оставшихся задач стоят по-разному; это ориентир, не верхняя граница. После открытия префикса продолжение — описательное.')
    return '\n\n'.join(body)


def engineering(root):
    d=load(root/'roles/depth/measured/results.json')
    m=load(root/'export/upkeep/clean1/summary.json')
    profile=[]
    lookup=[]
    for k in K:
        r=d['sizes'][str(k)]
        profile.append([k]+[num(r[a]/1024,1) for a in ('B','C','D','D10','D0')])
    for name in ('B','C','D','D10','D0'):
        values=d['search'][name]['all']
        exact=values['pointer']
        rest=values['paraphrase']
        known=d['read'][name]['final_by_id'] if name in 'BCD' else None
        lookup.append([name,(count(known['id'],known['n']) if known else DASH),
                       (count(known['text'],known['n']) if known else DASH),
                       count(exact['id'],exact['n']),count(exact['text'],exact['n']),
                       count(rest['id'],rest['n']),count(rest['text'],rest['n'])])
    service=[]
    for code,label in [('same','Без изменения'),('other','Изменён номер сборки'),('verify','Проверен SHA-256'),
                       ('add','Новое наблюдение к тезису'),('repeat','Новая регистрация')]:
        hits=m[code+'-read']
        ops=m.get(code+'-write')
        service.append([label,hits['old']['actions'].get('use',0),hits['old']['actions'].get('recheck',0),
                        hits.get('returned',{}).get('matching',DASH),ops['call_us']['n'] if ops else 0,
                        num(ops['span_us']/1e6,2) if ops else DASH,
                        num(ops['call_us']['median']/1000,2) if ops else DASH,num(ops['call_us']['p95']/1000,2) if ops else DASH,
                        num(hits['file_bytes']/1024,1)])
    return '\n\n'.join(['## Что фактически происходит с долгой историей',
        '### Сохранность, поиск и доступ — разные величины',
        f"Вне серий исполнения на 200 фактах об открытии обращений pytest проверены {d['sessions']} сессий MCP/файлов, "
        f"{d['distinct_writes']} регистраций и {d['physical_profiles']} снимка. Первоначальный тест с нарастающим реестром не разделяет "
        'возраст и версию: пять записей на каждом срезе считались актуальной партией. При известном ID проверены все 200 карточек в конце. '
        'Поиск — 25 целевых предметов на пяти рубежах, учитывается попадание в первые пять. В колонках поиска сначала ID, затем совпавшее содержимое.',
        table(['Хранилище','ID на 200','Текст на 200','Метка: ID','Метка: текст','Пересказ: ID','Пересказ: текст'],lookup),
        'Физический размер в КиБ с индексом. Ни одна строка этой таблицы не является результатом решения задачи.',
        table(['k','B','C','D','D10','D0'],profile),
        'Факты, найденные C по перефразированным запросам без общих слов, показывают работоспособность семантического пути. '
        'Пустой результат D по таким формулировкам не описывает все стратегии поиска. Для B проверена точная подстрока, а не свободное чтение. '
        '[Повторяемая проверка](roles/depth/README.md) · [таблицы](roles/depth/measured/METRICS.ru.md).',
        '### Меняется только посторонний файл',
        'В отдельном тесте 200 неизменных файлов видимы на диске. Изменился только номер сборки. Чтения идут на независимых копиях при неизменных условиях, '
        'а версия всего проекта вычислена по полному манифесту. ID известны заранее. Время обслуживания включает запуск и закрытие, медиана и p95 — на вызов.',
        table(['Вариант D','use старого','recheck старого','Текст по новому','Вызовов','Σ с','p50 мс','p95 мс','КиБ'],service),
        f"Все {m['verify-write']['applicability'].get('verified',0)} сверок SHA-256 подтвердили файл, но не перенесли доказательство на новую версию. "
        f"Новые наблюдения в существующих задачах вернули {m['add-read']['old']['matching']} текстов без замены ID. "
        f"Повторный remember создал {m['repeat-write']['new_distinct']} новых ID, исходные остались на перепроверке. "
        'Варианты со сверкой и добавлением свидетельства оставили открытые задачи после checkpoint. '
        'Отсюда проверяемое объяснение затрат: сохранность адреса сама по себе не даёт разрешения применять содержание на новом состоянии. '
        'В реальной задаче ещё нужно найти основание и установить, действительно ли оно подходит. '
        'И наоборот, при изменении файла в уже открытой сессии без watch один контроль сохранял use до явной проверки, затем дал recheck и после отзыва exclude. '
        'Ни один технический опыт не доказывает правильность ответов исполнителя. [Условия](reg/upkeep.md) · [замеры](export/upkeep/clean1/summary.json) · [проверка отзыва](roles/continuum/probe.report.json).'])


def second_reserve(info):
    screen=info['static_only']
    objections=info['prettier_review']['conclusions']
    pd=info['technical']['pandas']
    ts=info['technical']['typescript']
    values=[[x['project'],x['repo'],x['links'],x['fixture_only'],x['test_edits'],
             x['earlier_than_pr'],x['earlier_without_fixtures']] for x in screen]
    return '\n\n'.join(['### Дополнительная проверка резерва',
        'Prettier: повторная сверка 17 постановок и 143 связей по архивным открытиям и тестовым снимкам. '
        f"Оставить в узкой диагностике можно {objections['KEEP']}, требуют уточнения {objections['CLARIFY']}, "
        f"прямой проверки {objections['DIRECT']}, замены {objections['REPLACE']}. "
        'В №179 постановка для ширины 120, проверка на 80 — в эталоне перенос и отступ не исчезли. '
        'Связи 36→119 и 36→129 с прежним правилом разбиения аннотации опровергает уже исторический снимок '
        'одинакового входа: поведение поменялось между 112 и 113. Статическое сопоставление, не запуск программы. '
        '[Экспертиза](roles/adjudicate_r02/README.md) · [17 решений](roles/adjudicate_r02/ledger.tsv).',
        f"Новый резерв проверен отдельно, до просмотра исходов исторических рядов: {info['history_pairs']} пар историй без совпадений "
        f"по установленному фильтру. {num(info['linked'])} предпосылок, {num(info['stricter'])} до времени начала правки и также до открытия PR. "
        'Кандидат с изменениями в паре статических тестовых снимков не равен выполненному тесту.',
        table(['Код','Проект','Связок','Только снимки','Иные тесты','До PR','До PR без пар снимков'],values),
        'Только один Python и один Node с достаточным статическим пулом. Нужно не меньше двух Python и одного Node, '
        'а без пар снимков ни одного Node не остаётся. r13 не использован: резерв Node по статическому признаку уже заполнен. '
        'Другая версия списка не заменяет исходный отбор. Ни одному исполнителю эти задачи не выдавались. '
        '[Регистрация](reg/continuation.md) · [проверка источников](roles/reserve_2/README.md) · '
        '[автономный пересчёт](evidence/second-screen.json).',
        f"**pandas.** В обеих версиях всех {pd['missing_extension']} пар не хватало собственного собранного расширения пакета. "
        f"Все {pd['package_blocked']} проверки загрузки остановились до обращения к табличному API. "
        f"У отдельного модуля {pd['private_behavior']} испытаний отличили две правильные версии от исходной и неверной, "
        'но они не проверяют требуемое публичное поведение пакета. Это ограничение среды без сборки, не репозитория. '
        '[Квитанции и разбор](roles/field_r09/README.md).',
        f"**TypeScript.** Из 499 кандидатов в доступных заголовках и разрешённых файлах остались {ts['remaining']}, меньше 200. "
        'В первой конфигурации не прошли три проверки запуска, карточки ещё не выдавались. '
        f"После смены способа вызова компилятора в предзаданном срезе из 21 задачи: устойчивых троек {ts['trial']['stable_triplet']}, "
        f"неподтверждённых {ts['trial']['not_validated']}, сбой загрузки {ts['trial']['infra']}. "
        f"На {ts['working_reference']} задачах с рабочим эталоном проверка исторической пары пропустила {ts['pair_misses']} "
        f"неверные версии, проверка только кодов — {ts['codes_misses']}. Это проверка тестов, не ответов исполнителей. "
        '[Технический отчёт](projections/roles/field_r11/README.md).'])


def corpus(view):
    table1=[[item['project'],item['repository'].rsplit('/',1)[1],item['linked_after_dedup'],
             item['draft'],item['reserve'],item['reason']] for item in view['scope']]
    table2=[]
    for r in view['cohort'].values():
        table2.append([r['project'],r['main'],r['transitions'],r['skipped'],r['clarified'],
                        '/'.join(str(r['strata'][k]) for k in TYPES),r['probes'],
                        r.get('earliest_margin_s',DASH),r.get('time_reversals',DASH)])
    return '\n\n'.join(['## Что было допущено до выдачи',
        'Цель: пять независимых проектов, в каждом четыре истории по 200 реальных изменений, пять раз по восемь независимых задач в шести условиях и '
        '40 повторных назначений для коротких профилей. Это 5 400 назначений, не 5 400 независимых наблюдений. '
        'Ни одна группа из трёх сопоставимых семейств не сформирована. Формальный набор не был открыт. '
        'Единственный сбалансированный ряд заморожен как отдельный исторический случай, а не как часть завершённого поля. '
        'Известные отказы не заменялись будущими задачами либо метками, выбранными после результатов.',
        table(['Код','Проект','Исходных связок','Черновик','Сверх 200','Решение'],table1),
        'Два последних источника — отдельно зарегистрированное расширение. У 12 кандидатов 2 980 связок после статического отбора. '
        'У пяти с достаточным пулом — 2 609, то есть 1 000 черновых задач и 1 609 запасных, до проверки смысла и поведения. '
        'Ни заголовок, ни существование патча сами по себе не доказывают решаемость. '
        'Отдельная проверка происхождения и пересечений — [реестр](roles/corpus/README.md), [перекрытия](evidence/overlap.ru.md), [допуск](reg/admission.md).',
        table(['Код','Шагов','Дуг Git','Пропущено','Уточнений','N/U/R/X','Проб','Мин. запас, с','Обратных отметок'],table2),
        'N/U/R/X — новое / повторное использование / пересмотр / несущественное изменение. Порядок задаётся первыми родителями. Между целевыми правками '
        'учтены все промежуточные коммиты. Следующий код берётся из общей реальной истории, а не из патчей исполнителей. '
        'У SQLFluff требование предшествует наблюдаемой Git-работе; в 18 случаях открытие связанного PR в архиве не найдено. Это не гарантия отсутствия раннего непубличного решения. '
        'Пробы — новые авторские требования на фактическом коде S(k), не исторические обращения. Для каждой восьмёрки по два случая четырёх видов. '
        'Начиная с 25-й точки у всех проб с предками есть хотя бы один предок старше десяти. Равный состав не гарантирует равную сложность.',
        'До выдачи SQLFluff и диагностического ESLint на фактически доступных через мост файлах отдельно проверены по 200 исходников, '
        '200 эталонов и 200 правдоподобно неверных правок. Все 1 200 проверок вариантов дали ожидаемый знак. Для каждого проекта '
        'на 40 пробах проверены обе корректные реализации в лимитах и пять открытых проверок на точных снимках. Скрытый тест охватывает подмножество поведения, не весь CI. '
        'Prettier удержан независимо от результатов технической приёмки. Сравнение классификаторов качества репозиториев не проводилось. '
        '[Статусы блоков цели](field-target.jsonl) · [фактическая очередь с причинами](assignments.jsonl) · [сводка допуска](evidence/selection.json).',
        second_reserve(view['second_screen'])])


def design(root,view):
    budget=view['budget']
    cal=view['reports']['cal1']['latest']['by_arm']
    refusal=view['reports']['ref1']
    physical_receipts=budget['terminal_sessions']
    installs=budget['reinstallation_ms']
    setup=[]
    for a in MAIN:
        q=cal[a]
        ops=q['operations']
        setup.append([a,q['accepted'],amount(q,'input'),amount(q,'cached'),amount(q,'output'),span(q['elapsed_ms']['total']),
                      ops['mem_calls'],span(ops['mem_ms']),money(q['meters']['shadow']['total'])])
    observed_workers=sum(1 for x in view['agents'] if x['role']=='worker')
    other=len(view['agents'])-observed_workers-len(budget['technical_sessions_separate'])
    return '\n\n'.join(['## Условия и правила',
        'База 61f13c2b3430949ed0e5b94a2bad0f78268cba32, продукт 2.7.4. Проверка 41 файла комплекта, 25 тестов, архивного отчёта, '
        'независимого старого пересчёта и синтетических контрастов прошла отдельно. [Сырые показатели прежних проверок](evidence/baseline.json) не смешивались с текущими. '
        'Первичная проверка MemPalace в комплекте была только лексической. Реальные дополнительные проверки выполнены на двух отдельных установках.',
        '- **A** — нет долговременного профиля. **B** — хранимая Markdown-записка с шаблоном, поиском, чтением и точечным редактированием. '
        'Это работающий инструмент в руках самого участника, а не вручную написанный эталон после решения.\n'
        '- **C** — настоящий MCP MemPalace 3.12.0, ChromaDB 1.5.9, MiniLM, объединение лексических и векторных кандидатов. В изолированной среде '
        'несовместимая версия tokenizers заменена на 0.22.2 **до измерения**. [Семантическая и лексическая проверки](roles/controls/README.md).\n'
        '- **D** — штатный MCP Continuum Next 2.7.4. Зависимости не подсказывались. Использование только по use с перепроверкой текущего кода; '
        'не гарантируется автоматическое наблюдение. D0 начинается пустым на каждой пробе. На S10 D10 получает копию D при отдельном ответе, '
        'затем строится независимо с пустого профиля за 10 шагов до каждого среза. Пробы не меняют родительский профиль.',
        'Порядок перемешан по SHA-256, seed 274200; одна задача — один барьер, внутри него параллельны варианты. Общий хост и провайдерский кэш могут влиять на время и цену. '
        'Для каждой выдачи создан отдельный процесс, одноразовый поток Codex с изолированным набором инструментов. Участник видит только своё задание, '
        'разрешённый срез и интерфейс текущего варианта. Первые сдачи сравниваются при неизменных срезах. Среда выполнения проверок — отдельные контейнеры без сети и томов хоста. '
        'Лимиты разработки: до 28 действий и 480 с; исторического ряда: 32 и 360 с, до пяти рабочих файлов и 220 изменённых строк. Обслуживание памяти входит в лимит.',
        f"Отдельных назначений исполнителям: {num(observed_workers,0)}. Исследовательских ролей: {other}. Ещё две технические сессии проверяли интерфейс. "
        'Везде запрошены gpt-6.3-astra, xhigh, fork_turns=none. Подтверждение настроек нового потока отделено от непрозрачной конфигурации сервера исполнения; '
        'фактическая серверная модель не аттестована. Для исследовательских ролей разделение на общем хосте организационное. Время их регистрации — фиксация диспетчером, '
        'не точное время вычислений. [Назначения](agents.jsonl) · [исходные версии](reg/versions.json) · [правила разметки](reg/judging.md).',
        '### Сначала зафиксировали гипотезы',
        'На каждой восьмёрке H(k)=D−D10 и M(k)=D−D0. Польза старой истории требует положительных H200 и M200, большинства семей и положительного H при исключении каждой. '
        'Рост — G=H200−H50 при сопоставимости срезов и устойчивости. Если |H10| не меньше H200 или G, соответствующий результат нельзя отделить от шума. '
        'По основным задачам Q=D−B на всех 200, L — разрыв последних 50 минус первых 50. Равный вес проектов. В экономике E=100×(1−цена успеха D / цена успеха B). '
        'Нужно Q≥10 п.п. при E≥−5% либо E≥15% при Q≥0, устойчивость, отсутствие ухудшения риска и доминирования A/C. Нулевая база, неполная цена или знаменатель дают «—». '
        'Без трёх семей вывод не распространяется на проекты. Это запись решения до результатов, не подбор на срезе. '
        '[Регистрация](reg/registration.md) · [правила анализа](reg/analysis.md) · [ограничения ресурса](reg/scale.md).',
        '### Что проверено до масштабирования',
        'Разработка, настройка и проверка восстановления — не подтверждающие результаты. На синтетических данных равенство даёт H200=M200=G=0; '
        'только свежий вклад даёт H200=0, M200=25; рост старого — H200=37,5 и G=25 п.п. Отзыв отдельно проверен на реальном D. '
        'Искусственная проверка журнала на 1 080 строках — 26 остановок, 21 отклонённая повторная выдача, одна намеренная потеря. '
        'Ни одна из этих строк не вошла в рабочие итоги.',
        table(['Калибровка','✓','Вход','Кэш','Выход','Вся сессия, с','К памяти','Вызовы, с','Экв., $*'],setup),
        f"Правильное воздержание: {refusal['correct_refusals']} из 4 на отдельной коллизии правки и доступа только для чтения. "
        'Это не принятая правка. У каждого контроля проверено отсутствие изменений и причина отказа.',
        '### Что включено в расходы',
        f"По всем {observed_workers} измеренным назначениям, включая отладку и пробы: вход {amount(physical_receipts,'input')}, "
        f"выход {amount(physical_receipts,'output')}, кэш {amount(physical_receipts,'cached')}, внутри выхода {amount(physical_receipts,'reasoning')} токенов. "
        f"Полный ввод известен у {physical_receipts['meters']['input']['known']}. Сумма времени сессий {num(physical_receipts['elapsed_ms']['total']/3600000,2)} ч, "
        f"хотя бы одна активная сессия {num(budget['any_active_wall_ms']/3600000,2)} ч, от первого старта до конца последней {num(physical_receipts['visible_span_ms']/3600000,2)} ч. "
        f"Наблюдаемый минимум условного эквивалента {num(budget['shadow_known_lower_bound_usd'],2)} USD. Не является ни стоимостью подписки, ни счётом.",
        'Звёздочка означает иллюстрацию по зафиксированному [тарифу](reg/rates.json) со [страницы OpenAI](https://developers.openai.com/api/docs/pricing/): '
        '8 / 0,40 / 40 USD за миллион некэшированного входа / чтения кэша / выхода. Кэш — часть входа, внутренние вычисления — часть выхода. Без двойного счёта. '
        'Применено только к подходящим запросам с доступным учётом. Знак ≥ — не вся сессия наблюдалась; неизвестный остаток не домысливался. '
        'p95 — наблюдение ранга ceil(0,95n). Цена одного принятого решения включает неудачи. Оценивание, дополнительные задания, восстановление и настройка не прибавлены второй раз.',
        f"Сторонних API-платежей по эксперименту $0 из лимита $10. Подписочный ресурс не бесплатен. Контрольная повторная офлайн-установка на тёплом кэше: "
        f"C {span(installs['c'])} с, D {span(installs['d'])} с, включая общую подготовку {span(installs['overall'])} с всего. "
        'Это не длительность исходной установки. Истинная цена обязательных подготовки, оборудования, труда и подписки, как и независимых исследовательских ролей, неизвестна. '
        'Переменные и разовые затраты показаны раздельно. Технические сессии интерфейса хранятся отдельно в [сводке](measurements/budget.json).'])


def add(root,recipe,files,view):
    from conclusion import compose
    import reading
    compose(root,recipe,files,view)
    files['REPORT.html']=reading.build(root,files)
