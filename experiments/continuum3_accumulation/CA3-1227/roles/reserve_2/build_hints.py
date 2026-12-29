"""Только статический разбор исходных тестов и деклараций среды. Скрипты не исполняются."""
from collections import Counter
import re
from common import PRIVATE, FAMILIES, encode, json, lines, save, sha
from qualify import read_blobs

TESTS={
 'py-test':rb'\b(?:async\s+)?def\s+test_?[A-Za-z0-9_]*\s*\(',
 'py-assert':rb'\bassert\b|[.](?:raises|assert[A-Z]\w*)\(',
 'js-test':rb'\b(?:it|test|describe|suite|testRule|runFormatTest)\s*\(',
 'rule-tester':rb'\b(?:RuleTester|ruleTester)\b',
 'mypy-case':rb'(?m)^\[case [^\]]+\]',
 'sqlfluff-fixture':rb'(?m)^\s*(?:pass_str|fail_str|fix_str|file|statement|select_statement|file_reference):',
 'jest-snapshot':rb'Jest Snapshot|exports\[',
}
BOOTSTRAP={'setup.py','setup.cfg','pyproject.toml','tox.ini','pytest.ini','requirements_dev.txt','package.json'}
RUNTIMES=('pytest','unittest','mocha','jest','tap','vitest','ava','nose')


def inspect(key,cards):
    d=PRIVATE/key
    files={info['oid']:p for card in cards for p,info in card['build_manifests'].items() if p in BOOTSTRAP and info['bytes']<=300_000}
    patterns={}
    for oid,blob in read_blobs(key,files):
        text=blob.decode('utf-8','replace')
        hooks=[]
        runtime=None
        if files[oid]=='package.json':
            try:
                meta=json.loads(text)
                runtime=meta.get('engines',{}).get('node')
                hooks=sorted(set(meta.get('scripts',{}))&{'install','postinstall','preinstall','prepare'})
            except (ValueError,TypeError,AttributeError):
                runtime=None
        else:
            m=re.search(r'''(?im)^\s*(?:requires-python|python_requires)\s*=\s*['"]?([<>=~^!0-9.,* ]+)''',text)
            if m:
                runtime=m[1].strip()
        if not isinstance(runtime,str) or not re.fullmatch(r'[<>=~^!0-9.,* |xXv-]{1,60}',runtime):
            runtime=None
        patterns[oid]=dict(path=files[oid],sha256=sha(blob),runtime_literal=runtime,
                test_runner_mentions=[r for r in RUNTIMES if re.search(r'\b'+r+r'\b',text,re.I)],hook_names=hooks)
    tests=list({c['outputs'][p]['oid'] for c in cards for p in c['test_paths']})
    signals={}
    for i in range(0,len(tests),80):
        for oid,blob in read_blobs(key,tests[i:i+80]):
            signals[oid]=dict(sha256=sha(blob),signatures=[name for name,pattern in TESTS.items() if re.search(pattern,blob)])
    summary=Counter()
    markers=Counter()
    with (d/'build_hints.jsonl').open('wb') as f:
        for c in cards:
            manifest={p:patterns[b['oid']] for p,b in c['build_manifests'].items() if b['oid'] in patterns}
            post={p:signals[c['outputs'][p]['oid']] for p in c['test_paths']}
            labels={name for item in post.values() for name in item['signatures']}
            markers.update(sorted(labels))
            summary.update(dict(any_test_signature=bool(labels),literal_runtime=any(x['runtime_literal'] for x in manifest.values()),
                         install_or_prepare=any(x['hook_names'] for x in manifest.values()),
                         named_lock=c['lockfile_seen']))
            f.write(encode(dict(id=c['id'],pre_build=manifest,post_test=post)))
    report=dict(project=key,rows=len(cards),counts=summary,post_test_signatures=markers,executed=0)
    save(d/'build_hints.json',report)
    print(key,len(cards),dict(summary),flush=True)


if __name__=='__main__':
    import sys
    for key in sys.argv[1:]:
        inspect(key,list(lines(PRIVATE/key/'deduplicated.jsonl')))
