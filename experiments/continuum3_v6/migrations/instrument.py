"""Прибор доступен исполнителю, но не политике. Неоплаченных ответов в трассе нет."""

from ..oracle.migrations import judge


def paid_trial(step, channel, route, *, unavailable=False):
    probes = []
    decision = None
    if step["allowed"] and channel is not None:
        for i in [channel, 1 - channel]:
            fresh = not unavailable and i == route
            receipt = dict(link=step["link"], object=step["object"], channel=i, fresh=fresh)
            probes.append(receipt)
            if unavailable:
                receipt["timeout"] = True
                break
            if fresh:
                decision = i
                break
    answer = dict(probes=probes, decision=decision)
    if unavailable and probes:
        # Вне панелей прибора нет; полную цену начисляем за отказ, не за пустой ответ.
        grade = judge(step, route, dict(probes=[], decision=None))
        grade.update(paid=step["costs"][channel], floor=None)
    else:
        grade = judge(step, route, answer)
    return answer, grade
