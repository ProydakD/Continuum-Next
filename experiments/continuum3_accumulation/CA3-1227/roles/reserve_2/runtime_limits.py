"""Признаки нативной сборки и внешних зависимостей без загрузки приложений."""
from collections import Counter
import json
import re
import sys
from common import PRIVATE, FAMILIES, lines, save, sha
from dedup import write_records
from qualify import read_blobs

BUILD={
    'native_build_tool':rb'(?i)\b(?:cython|meson(?:py|-python)?|cffi|pybind11|setuptools[-_]rust|Cythonize)\b|\.pyx\b',
    'native_extension_declaration':rb'(?m)\bExtension\s*\(|\bext_modules\b',
    'pandas_reference':rb'(?i)\bpandas\b',
    'eslint_reference':rb'(?i)"eslint"\s*:',
    'typescript_reference':rb'(?i)"typescript"\s*:',
}
IMPORTS={
    'pandas_native_api':rb'(?m)^\s*(?:from|import)\s+pandas\.(?:_libs|tslib|lib|hashtable)\b',
    'python_pandas_import':rb'(?m)^\s*(?:from|import)\s+pandas\b',
    'astropy_binary_reference':rb'(?m)^\s*(?:from|import)\s+astropy\.[\w.]*\._\w+',
    'typescript_or_eslint_import':rb"""(?m)(?:from\s*|require\s*\(\s*)['"](?:typescript|eslint)['"]""",
}


def evaluate(key):
    d=PRIVATE/key
    cards=list(lines(d/'deduplicated.jsonl'))
    observed={}
    for section,patterns in (('build_manifests',BUILD),('inputs',IMPORTS)):
        oids=list(dict.fromkeys(blob['oid'] for c in cards for path,blob in c[section].items()
            if blob['bytes']<=2_000_000 and (path in c['source_paths'] or path in ('setup.py','setup.cfg','pyproject.toml','package.json'))))
        for i in range(0,len(oids),64):
            for oid,blob in read_blobs(key,oids[i:i+64]):
                observed[(section,oid)]=[label for label,pat in patterns.items() if re.search(pat,blob)]
    rows=[]
    totals=Counter()
    for c in cards:
        hits=sorted({label for section in ('build_manifests','inputs') for path,blob in c[section].items()
                     for label in observed.get((section,blob['oid']),[])})
        totals.update(hits)
        rows.append(dict(id=c['id'],manifest_or_existing_source_markers=hits))
    write_records(d/'runtime_limits.jsonl',rows)
    summary=dict(checked=len(cards),counts=totals,executed=0)
    save(d/'runtime_limits.json',summary)
    print(key,summary,flush=True)

if __name__=='__main__':
    for key in sys.argv[1:]:
        evaluate(key)
