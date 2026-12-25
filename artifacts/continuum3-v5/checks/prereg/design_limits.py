"""До закрытых данных: структурные пределы дизайна. Без семян, генерации и чтения заданий."""
import json
import math
from collections import Counter
from fractions import Fraction as F
from itertools import combinations


def applicability():
    # K = число устойчиво изменённых связей. Два первых отрицательных
    # свидетельства не могли быть предвидены групповой частью LINK.
    cases = [Counter({k: F(1)}) for k in (0, 1, 2)]
    cases += [Counter({3: F(2, 3), 2: F(1, 3)}), Counter({8: F(1)}),
              Counter({k: F(math.comb(8, k), 256) for k in range(9)})]
    assert all(sum(case.values()) == 1 for case in cases)

    def avg(fn):
        return sum(p * fn(k) for case in cases for k, p in case.items()) / len(cases)

    changes = avg(lambda k: k)
    fixable = avg(lambda k: max(0, k - 2))
    # В каждом сценарии ровно одно запрещённое задание в первом цикле.
    # После первого цикла: 40/50 разрешённых, цены 1 и 1 либо 1 и 2 в случайном порядке.
    useful = (F(1) + (F(1) + F(40, 47) / 2) + F(1) + (F(1) + F(50, 57) / 2)) / 4
    surcharge = (F(1, 47) + F(3, 2 * 47) + F(1, 57) + F(3, 2 * 57)) / 4
    baseline = useful + changes * surcharge
    max_saving = fixable * surcharge
    upper = max_saving / baseline
    assert upper == F(217295, 7946816) < F(3, 100)
    return dict(mean_changes=str(changes), max_avoidable_mean=str(fixable), expected_last=float(baseline),
                upper_saving=float(max_saving), upper_ratio=str(upper), upper=float(upper),
                prereg_effect=0.03, nominal_alternative=0.06)


def split(width, unknown, span):
    # В правдоподобной подмене из K+1 допустимых миров значимы K пар:
    # исходное чтение против одного из K переворотов неизвестного бита.
    # SPLIT максимизирует число охваченных неизвестных на единицу цены.
    ring = [1] * unknown + [0] * (width - unknown)
    coverage = [sum((ring + ring)[i:i + span]) for i in range(width)]
    ids = list(range(width))
    costs = [1 + i % 3 for i in ids]
    counts = Counter()
    for cheap in combinations(ids, costs.count(1)):
        for mid in combinations([i for i in ids if i not in cheap], costs.count(2)):
            price = [1 if i in cheap else 2 if i in mid else 3 for i in ids]
            i = max(ids, key=lambda j: (F(coverage[j], price[j]), -price[j]))
            counts[coverage[i]] += 1
    # При равенстве ранга и цены покрытие совпадает, расположение неисправности равномерно.
    miss = sum(F((unknown - c) * n, unknown * counts.total()) for c, n in counts.items())
    clean_gap = 1 - F(counts[unknown], counts.total())
    return miss, clean_gap


def false_evidence():
    mesh, clean_mesh = split(8, 6, 7)
    ring, clean_ring = split(9, 5, 5)
    # На остальных двух (очевидных) разрешимых подменах выигрыша нет.
    main = (mesh + ring) / 4
    guard = (clean_mesh + clean_ring) / 6
    assert main == F(33, 560) and guard == F(1, 6)
    return dict(miss_mesh=str(mesh), miss_ring=str(ring), main=str(main), guard=str(guard),
                expected_effect=float(main))


def vi():
    # Верхний предел e-value при всех победах одинаков для каждого проекта.
    def e(n, t):
        z = (1-t)/(1+t)
        return 0.5 * (1 + 0.999 * z)**n + sum((1 + 2**-k * z)**n for k in range(1, 17))/32

    def lower(n, alpha):
        left, right = -1.0, 1.0
        for _ in range(48):
            mid = (left + right) / 2
            if e(n, mid) >= 1/alpha:
                left = mid
            else:
                right = mid
        return left

    assert e(6, .05) < 400
    return {str(n): dict(all_win_max_e=e(n, .05), best_lower_primary=lower(n, .0025),
                         best_lower_descriptive=lower(n, .025)) for n in (4, 6)}


if __name__ == "__main__":
    print(json.dumps(dict(I=applicability(), II=false_evidence(), VI=vi()), indent=2))
