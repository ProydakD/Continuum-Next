"""Исполнять только в изолированном контейнере. SQL — строки для парсера."""
import json
from pathlib import Path
import sys
import warnings

warnings.filterwarnings('ignore')
sys.path[:0] = [str(Path('src').resolve()), '/tmp/deps']


def check():
    from sqlfluff.core import Linter
    spec = json.loads(Path('spec.json').read_bytes())
    worker = Linter(dialect=spec['dialect'])

    def parse(sql):
        result = worker.parse_string(sql)
        problems = result.violations if hasattr(result,'violations') else result[1]
        if problems:
            return 'reject'
        tree = result.tree if hasattr(result,'tree') else result[0]
        if tree is None or tree.raw != sql:
            return 'loss'
        if list(tree.recursive_crawl('unparsable')):
            return 'reject'
        if not any(seg.raw.strip() for seg in tree.recursive_crawl('statement','select_statement')):
            return 'empty'
        return 'ok'

    # Сначала доказать работоспособность конкретного диалекта и чувствительность к ошибкам.
    good = 'SELECT title FROM books'
    bad = 'SELECT title FROM ('
    if spec['dialect']=='soql':
        good = 'SELECT Name FROM Account'
        bad = 'SELECT Name FROM ('
    if parse(good)!='ok' or parse(bad)!='reject':
        return ['control']
    checks = [parse(case) for case in spec['positive']]
    return ['assessed', *checks]


try:
    verdict=check()
except Exception as exc:
    import traceback
    frames = traceback.extract_tb(exc.__traceback__)
    detail = [Path(f.filename).name+':'+str(f.lineno) for f in frames[-3:]]
    if isinstance(exc,ModuleNotFoundError) and exc.name.isidentifier():
        detail.append(exc.name)
    verdict=['error',type(exc).__name__,*detail]

print('CHECK:'+json.dumps(verdict))
