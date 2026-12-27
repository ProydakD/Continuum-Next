import json


# Поле, требуемое значение, закрытый набор разрешённых полей (None — открытый).
orders = [
    ("page", 1, None), ("sort", "asc", None), ("page", 2, {"page"}),
    ("tag", "x", {"tag"}), ("page", 2, None), ("lang", "ru", None),
    ("tag", "y", None), ("sort", "desc", {"sort", "tag"}),
]


def accepts(order, raw):
    name, expected, allowed = order
    obj = json.loads(raw)
    return obj.get(name) == expected and (allowed is None or obj.keys() <= allowed)


def print_batch(merge):
    pending = list(range(len(orders)))
    sizes, rejected = [], []
    while pending:
        recipients = [pending.pop(0)]
        name, value, _ = orders[recipients[0]]
        obj = {name: value}
        if merge:
            for j in pending:
                field, other, _ = orders[j]
                if field not in obj or obj[field] == other:
                    obj[field] = other
                    recipients.append(j)
                    pending.remove(j)
                    break
        raw = json.dumps(obj)
        sizes.append(len(raw.encode()))
        rejected.extend(i for i in recipients if not accepts(orders[i], raw))
    return dict(copies=len(sizes), bytes=sum(sizes), rejected=rejected)


print(json.dumps({"separate": print_batch(False), "co_print": print_batch(True)}))
