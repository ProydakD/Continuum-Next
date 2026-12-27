from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
forms = import_module("experiments.tide.152.run")
runtime = import_module("experiments.tide.154.run")

def fields(rows):
    a, b = [r for r in rows if r['kind'] == 'evidence'][:2]
    return a.keys() & b.keys() & {'source', 'conditions', 'version', 'sha256'}


def invoice(rows, keys):
    body = [forms.bare(r) for r in rows]
    obs = [b for b, r in zip(body, rows) if r['kind'] == 'evidence']
    header = {}
    if len(obs) > 1:
        for key in sorted(keys):
            if key in obs[0] and all(r.get(key) == obs[0][key] for r in obs):
                header[key] = obs[0][key]
                for r in obs:
                    del r[key]
    return [header, body] if header else [None, body]


def restore(invoice, kinds):
    header, body = invoice
    return [dict((header or {}) if k == 'evidence' else {}, **row, kind=k)
            for row, k in zip(body, kinds, strict=True)]


if __name__ == '__main__':
    tests, batches = runtime.cases('test_261_warnings')
    keys = fields(lab.capture()[0])
    exact = saved = used = 0
    for b in batches:
        h, body = invoice(b, keys)
        used += bool(h)
        exact += restore([h, body], [r['kind'] for r in b]) == b
        saved += forms.size(list(map(forms.bare, b))) - forms.size([h, body] if h else body)
    print(json.dumps(dict(tests=tests, unique=len(batches), exact=exact,
                          fields=sorted(keys), invoices=used, saved=saved)))
