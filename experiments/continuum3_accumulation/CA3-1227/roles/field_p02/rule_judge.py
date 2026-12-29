"""Внутри контейнера. Загружаем ровно целевое правило и проверяем сообщения и результат правки."""
import json
from pathlib import Path
import sys
import warnings

warnings.filterwarnings('ignore')
sys.path[:0] = [str(Path('src').resolve()), '/tmp/deps']


def check():
    from sqlfluff.core import FluffConfig, Linter
    spec=json.loads(Path('spec.json').read_bytes())
    rule=spec['rule']
    config=FluffConfig(configs=spec.get('configs',{}),
                       overrides=dict(dialect=spec['dialect'],rules=rule))
    worker=Linter(config=config)

    def lint(sql):
        check=worker.lint_string(sql,fix=False)
        violations=list(check.get_violations())
        if any(v.rule_code()!=rule for v in violations):
            raise ValueError('non-target diagnostic')
        for v in violations:
            if 'exception' in v.desc().lower() or 'traceback' in v.desc().lower():
                raise RuntimeError('invalid diagnostic')
        return bool(violations)

    out=[]
    for test in spec['positive']:
        sql=test['sql']
        warning=lint(sql)
        if test['state']=='clean':
            passed=not warning and worker.lint_string(sql,fix=True).fix_string()[0]==sql
        elif test['state']=='warning':
            passed=warning
        else:
            assert test['state']=='fix'
            patched=worker.lint_string(sql,fix=True).fix_string()[0]
            passed=warning and patched==test['fixed'] and not lint(patched)
            if passed:
                passed=worker.lint_string(patched,fix=True).fix_string()[0]==patched
        out.append('ok' if passed else 'mismatch')
    if not any(t['state'] in ('warning','fix') for t in spec['positive']):
        raise ValueError('missing rule activation')
    return ['assessed',*out]


try:
    verdict=check()
except Exception as exc:
    import traceback
    frames=traceback.extract_tb(exc.__traceback__)
    detail=[Path(f.filename).name+':'+str(f.lineno) for f in frames[-3:]]
    if isinstance(exc,ModuleNotFoundError) and exc.name.isidentifier():
        detail.append(exc.name)
    verdict=['error',type(exc).__name__,*detail]

print('CHECK:'+json.dumps(verdict))
