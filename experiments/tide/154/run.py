from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
forms = import_module("experiments.tide.152.run")
import runpy
import unittest


def cases(name='test_freshness'):
    module = runpy.run_path(f'tests/{name}.py')
    suite = unittest.TestSuite()
    for cls in module.values():
        if isinstance(cls, type) and issubclass(cls, unittest.TestCase):
            suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    result = unittest.TestResult()
    batches = lab.capture(lambda _: suite.run(result))
    if not result.wasSuccessful():
        raise AssertionError(result.errors + result.failures)
    unique = []
    for batch in batches:
        if batch not in unique:
            unique.append(batch)
    return result.testsRun, unique


def nest(rows, single=False):
    items = []
    for row in rows:
        last = items[-1] if items else None
        if (row['kind'] == 'evidence' and isinstance(last, list)
                and (not single or len(last) == 1) and row['claim'] == last[0]['id']):
            last.append({k: v for k, v in forms.bare(row).items() if k != 'claim'})
        else:
            items.append([forms.bare(row)] if row['kind'] == 'claim' else row)
    return items


def expand(items):
    for item in items:
        if isinstance(item, list):
            yield dict(item[0], kind='claim')
            for obs in item[1:]:
                yield dict(obs, kind='evidence', claim=item[0]['id'])
        else:
            yield item


if __name__ == '__main__':
    tests, batches = cases()
    print(json.dumps(dict(tests=tests, unique=len(batches),
                          links=[sum(len(b)-len(nest(b, s)) for b in batches) for s in (True, False)],
                          exact=sum(list(expand(nest(b))) == b for b in batches))))
