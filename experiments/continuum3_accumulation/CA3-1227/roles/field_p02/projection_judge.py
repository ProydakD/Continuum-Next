"""Проверка предметных свойств дерева или диагностик; запуск только внутри Docker."""
import json
from pathlib import Path
import sys
import warnings

warnings.filterwarnings('ignore')
sys.path[:0]=[str(Path('src').resolve()),'/tmp/deps']


def main():
    from sqlfluff.core import FluffConfig,Linter
    spec=json.loads(Path('spec.json').read_bytes())
    options={'dialect':spec['dialect']}
    if spec.get('rule'):
        options['rules']=spec['rule']
    worker=Linter(config=FluffConfig(overrides=options))

    def tree(sql):
        parsed=worker.parse_string(sql)
        issues=parsed.violations if hasattr(parsed,'violations') else parsed[1]
        if issues:
            return None
        root=parsed.tree if hasattr(parsed,'tree') else parsed[0]
        if not root or root.raw!=sql or list(root.recursive_crawl('unparsable')):
            return None
        return root

    def inspect(case):
        sql=case['sql']
        root=tree(sql)
        if not root:
            return 'reject'
        goal=spec['projection']
        if goal=='whitespace':
            pieces=[s for s in root.iter_raw_seg() if s.type in ('whitespace','newline')]
            passed=bool(pieces) and all(s.is_whitespace for s in pieces)
        elif goal=='function_type':
            passed=any(s.raw.upper().startswith('CONVERT') and any(
                n.raw.upper()==case['type'] for n in s.recursive_crawl('data_type'))
                       for s in root.recursive_crawl('function'))
        elif goal=='unsigned':
            passed=any('UNSIGNED' in s.raw.upper() for s in root.recursive_crawl('data_type'))
        elif goal=='lateral':
            passed=any(s.raw.lower().endswith(case['end']) for s in root.recursive_crawl(
                'lateral_view_clause','lateral_view','lateral_view_expression'))
        elif goal=='retain':
            output=worker.lint_string(sql,fix=True)
            fixed=output.fix_string()[0]
            passed=fixed==sql
        else:
            report=worker.lint_string(sql,fix=False)
            violations=list(report.get_violations())
            if any(v.rule_code()!=spec['rule'] or 'exception' in v.desc().lower()
                   for v in violations):
                raise ValueError('non-target diagnostic')
            if case.get('clean'):
                passed=not violations
            elif goal=='anchor':
                def lineno(v):
                    return v.line_no() if callable(v.line_no) else v.line_no
                passed=[lineno(v) for v in violations]==case['lines']
            elif goal=='quotes':
                passed=bool(violations) and all(chr(96)*2 not in v.desc() for v in violations)
                passed=passed and all(any(w in v.desc().upper() for v in violations) for w in case['terms'])
            elif goal=='function_message':
                passed=len(violations)==1 and all(w in violations[0].desc().upper() for w in case['terms'])
            else:
                raise ValueError('unsupported projection')
        return 'ok' if passed else 'mismatch'

    if not tree('SELECT col FROM tab') or tree('SELECT (n FROM tab'):
        return ['control']
    return ['assessed',*[inspect(item) for item in spec['positive']]]


try:
    verdict=main()
except Exception as exc:
    import traceback
    frames=traceback.extract_tb(exc.__traceback__)
    detail=[Path(f.filename).name+':'+str(f.lineno) for f in frames[-3:]]
    if isinstance(exc,ModuleNotFoundError) and exc.name.isidentifier():
        detail.append(exc.name)
    verdict=['error',type(exc).__name__,*detail]

print('CHECK:'+json.dumps(verdict))
