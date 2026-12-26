"""Опциональная упаковка короткой истории. Не применяется в основной серии II."""

from copy import deepcopy

from .journal import _Task, _json


def pack(events, book):
    # До первой записи проверяем ссылки, включая ссылки внутри истории.
    preview = deepcopy(book)
    receipts, batches = [], []
    scope, rows, entries = None, [], []
    for event in events:
        if rev := preview.repeated(event):
            receipts.append(dict(rev=rev, repeated=True))
            continue
        target, fragment = preview.prepare(event)
        if (scope != target or len(entries) + len(fragment) > 64
                or len(_json(rows + [event])) > 4000
                or len(_json(entries + fragment).encode()) > 16384):
            scope, rows, entries = target, [], []
            batches.append((scope, rows, entries))
        rows.append(event)
        entries.extend(fragment)
        preview.tasks.setdefault(scope, _Task(""))
        preview.append(event, scope, 0)
        receipts.append(dict(rev=len(preview.records), repeated=False))
    return batches, receipts
