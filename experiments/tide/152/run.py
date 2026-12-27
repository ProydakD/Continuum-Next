from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")

def pair(rows):
    a, b = rows
    return (a['kind'], b['kind']) == ('claim', 'evidence') and b['claim'] == a['id']


def learned(rows):
    return len(rows) == 4 and pair(rows[:2]) and pair(rows[2:])


def bare(row):
    return {k: v for k, v in row.items() if k != 'kind'}


def pack(rows):
    if not pair(rows):
        raise ValueError('not a pair')
    a, b = map(bare, rows)
    del b['claim']
    return [a, b]


def unpack(form):
    a, b = form
    return [dict(a, kind='claim'), dict(b, kind='evidence', claim=a['id'])]


def size(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    rows, = lab.capture(lab.demo.export_scenario)
    assert learned(lab.capture()[0])
    forms = [pack(rows[i:i+2]) for i in range(0, len(rows), 2)]
    restored = sum(map(unpack, forms), [])
    print(json.dumps(dict(pairs=len(forms), manual=size(rows),
                          typed=size(list(map(bare, rows))), forms=size(forms),
                          exact=restored == rows, states=lab.states(restored))))
