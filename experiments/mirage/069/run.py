import json
from itertools import combinations_with_replacement


def calendars(windows):
    early = [a for a, _ in windows]
    batch = [-1] * len(windows)
    for i in sorted(range(len(windows)), key=lambda j: windows[j][1]):
        if batch[i] >= 0:
            continue
        day = windows[i][1]
        open_letters = [j for j, (start, end) in enumerate(windows)
                        if batch[j] < 0 and start <= day <= end]
        for j in sorted(open_letters, key=lambda j: windows[j][1])[:3]:
            batch[j] = day
    return early, batch


def week(slots):
    saved = peak = overdue = contact = urgent = delay = cases = 0
    for windows in combinations_with_replacement(slots, 5):
        cases += 1
        early, batch = calendars(windows)
        contact += len(set(early))
        saved += len(set(early)) - len(set(batch))
        peak = max(peak, max(map(batch.count, batch)))
        for (start, end), day in zip(windows, batch):
            overdue += day > end
            urgent += start == end and day != start
            delay += day - start
    return dict(cases=cases, original_days=contact, days_saved=saved, peak=peak,
                overdue=overdue, urgent_delayed=urgent, waiting_days=delay)


print(json.dumps({"loose": week([(d, d+2) for d in range(5)]),
                  "tight": week([(1, 1), (2, 2), (1, 2), (2, 3), (3, 3)])}))
