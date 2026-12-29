"""После раскрытия: условный размер отдельной проверки чувствительности, не новый план выдачи."""
from facts import MONEY_SCALE, check


def projection(records):
    development = [x for x in records if x['run'] == 'dev1']
    keys = [(x['role'], x['step'], x['slot'], x['arm']) for x in development]
    source = dict(zip(keys, development))
    check(len(source) == len(development) == len({x['id'] for x in development}), 'projection: duplicate')
    main = [('main', k, 0, a) for k in range(1, 26) for a in 'ABCD']
    short = [('rebuild', k, 0, 'D10') for k in range(16, 26)]
    def probes(groups, k=25):
        return [('probe', k, slot, a) for slot in range(1, 9) for a in groups]
    six = ('A', 'B', 'C', 'D', 'D10', 'D0')
    check(set(keys) == set(main + short + probes(six) + probes(six, 10)), 'projection: dev1 coverage')

    def bill(units):
        data = [source[key] for key in units]
        check(all(x['completed_meter'] and x['paired_meter'] and x['recorded']['shadow'] is not None
                  for x in data), 'projection: incomplete resource evidence')
        return dict(sessions=len(units), elapsed_sum_ms=sum(x['elapsed'] for x in data),
                    tokens=sum(x['recorded']['input'] + x['recorded']['output'] for x in data),
                    shadow_deci_microusd=sum(x['recorded']['shadow'] for x in data))

    # Калибровка и независимая копия — веса на наблюдаемых затратах, не копирование результатов.
    weights = dict(open_gate=probes(('A', 'D0')), history=main, recent=short,
                   primary=probes(six), twin=probes(('D',)))
    return dict(status='sensitivity_only_not_registered', projection_from='dev1', actual_usd=None,
                includes_judges_and_design=False, per_phase={k: bill(v) for k,v in weights.items()},
                all_if_gate_passes=bill(sum(weights.values(), [])), additional_issued=0)


def explain(budget):
    from narrative import table, num
    phases = [('Калибровка A и D0: 8 других задач', 'open_gate'), ('25 задач в A, B, C, D', 'history'),
              ('D10: шаги 16–25 с нуля', 'recent'), ('8 закрытых задач в шести условиях', 'primary'),
              ('Те же 8: независимая копия D', 'twin')]
    def entry(label, b):
        return [label, b['sessions'], num(b['tokens'], 0), num(b['elapsed_sum_ms'] / 3_600_000, 2),
                num(b['shadow_deci_microusd'] / MONEY_SCALE, 2)]
    rows = [entry(label, budget['per_phase'][k]) for label, k in phases]
    rows.append(entry('При прохождении калибровки', budget['all_if_gate_passes']))
    return '\n\n'.join([
        '### Сколько ресурсов нужно для проверки чувствительности',
        'Расчёт после раскрытия. Это предложение, не выданные задания и не разрешение на расходы. '
        'Один новый проект разработки и один рубеж после 25 задач позволяют проверять механизм, но не рост. '
        'До старта проверить на других открытых задачах, не упираются ли A и D0 в потолок. '
        'Если хотя бы одна из этих двух серий снова решает всё или тесты принимают устаревшие правки, остановиться до длинной части.',
        'На общей хронологии нужны четыре различимых решения не позднее шага 14. Два на шаге 25 '
        'действуют, ещё два явно отменены. Не повторять сами ранние подсказки в последних десяти заданиях. '
        'Один и тот же текущий код должен позволять перепроверку. Две новые задачи на действующие решения, две на отменённые, '
        'ещё две с похожим, но неприменимым опытом и две несвязанные. '
        'Новые пробы не продолжают историю. Сопоставить результаты с разбросом двух независимых чтений D '
        'на тех же снимках. Выигрыш только у активного правила и успешный отказ от обоих отменённых '
        'правил важнее совпадения формулировок. Перед запуском отдельно зарегистрировать задания, суд и порог чувствительности.',
        table(['Этап', 'Сессии', 'Вход + выход', 'Сумма часов', 'Экв., $*'], rows),
        'Нагрузки взяты из [открытой разработки](measurements/dev1/measures.jsonl), не из финальных исходов. '
        'Калибровка оценена по A и D0 на S25; вторая копия D — по затратам первой на S25. '
        'Повторно взвешены ресурсы, не исходы. Часы — занятость всех сессий в сумме, не календарный срок. '
        'Это условный пересчёт с кэшем, не счёт или верхний предел. Подготовка данных, работа оператора, '
        'независимых читателей и проверяющих сверх этих сессий не оценены. '
        'Пройти такую проверку — основание обсуждать более крупное исследование, а не выпуск продукта. '
        '[Состав оценки](measurements/next-sensitivity.json).'])
