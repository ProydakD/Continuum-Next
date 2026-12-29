"""Предметные границы для новых историй; до испытаний и разметки."""
import re

CODE={
    'r08':r'(?:xarray|xray)/core/(?!dask_|parallel|datatree_io|_aggregations|_typed_ops|formatting_html)[a-z_]+\.py',
    'r09':r'pandas/core/(?!interchange/|_numba/|computation/|arrays/arrow/|tools/excel|tools/clipboard|dtypes/concat_arrow|.*(?:arrow|numba|cython|pyarrow|pytables|parquet|sql|dask))[\w/]+\.py',
    'r10':r'packages/babel-(?:parser|types|traverse|generator|plugin-(?:syntax|transform)-[a-z0-9-]+)/src/[\w./-]+\.[cm]?[jt]sx?',
    'r11':r'src/compiler/(?:parser|scanner|checker|types|diagnosticMessages|utilities|binder|core|factory/[\w-]+|nodeFactory)\.ts',
    'r12':r'astropy/(?:table|units)/(?!connect|io/|tests/|physical|astrophys|equivalenc|quantity_helper|photometric|si.py|cgs.py|function/logarithmic|cds.py|imperial.py|format/(?:fits|vounit|cds|ogip))[\w/]+\.py',
    'r13':r'packages/eslint-plugin/src/rules/[\w/-]+\.ts',
}

# Дополнительные ограничения на область применяются до дедупликации.
PUBLIC_TOPIC=re.compile(r'(?i)https?://(?!github\.com/)|\b(?:malicious|ransomware|private[._ -]?key|webhook|filesystem|readfile|writefile|unlink|token leak|api keys?|access keys?|ssh|sockets?|crypt\w*|hashlib|captcha|blockchain|phishing|secrets?|ssl|tls|httpclient|cookies?|identifying|identity theft|unauthorized|email|x509|openssl|ecdsa|ecdh|rsa|dhcp|smtp|imap|http|https|ftp|urlopen|s3fs|fsspec|requests|fetch|spawn|runInNewContext|child_process|shell|vm|ssn|passport|social.security|jwt|xss|injection attack|dos attack|denial of service|malware|exfiltration|credential\w*)\b')
PYTHON_IO=re.compile(r'(?i)(?:^|[/\W_])(?:db|databases?|open|read|write|loadtxt|savetxt|read_csv|read_excel|to_csv|to_excel|read_sql|to_sql|read_json|to_json|to_netcdf|open_dataset|open_dataarray|read_parquet|to_parquet|read_hdf|to_hdf|netcdf\w*|hdf\w*|parquet|pyarrow|numba|cython|cffi|pytables|sql|dask|distributed|zarr|backends?|open_mfdataset|plot\w*|matplotlib|paths?|url|file|files|fileobj|tmpdir|tmp_path|tempfile|tempdir|pickle|to_pickle|io|fromfile|tofile|fopen|api_url|cloud)(?:$|[/\W_])')
ASTRO=re.compile(r'(?i)(?:^|[/\W_])(?:constants?|spectral|radiation|astrophysics|cosmology|models?|fits|votable|astrometry|gaia|coordinates?|observatory|gravit\w*|photon\w*|velocity|redshift|simulat\w*|scipy|h5py|pandas|matplotlib|asciitable)(?:$|[/\W_])')
NODE=re.compile(r'(?i)(?:^|[/\W_])(?:exec|execute|eval|runIn\w+|require\.resolve|moduleResolution|services?|tsserver|projectReference\w*|projects?|host|emitFiles|writeFile|readFile|infrastructure|installer|repl|transpileModule|process\.env|process\.exec\w+|loadPlugin|runtime|webassembly|wasm|standalone|integration|bootstrap|bundler|watchMode|packageManager|package\.json)(?:$|[/\W_])')
EXTRA_CODE=re.compile(r'\.(?:pyx|pxd|pxi|h|c|cpp|cc|f90|so|dll|dylib|exe|bat|cmd|ps1|sh|wasm|jar|java|ipynb|toml|ini|cfg|json5|lock|whl|zip|gz|dat|bin|npy|npz)$', re.I)

def out_of_scope(key, text):
    return bool(PUBLIC_TOPIC.search(text) or
                (key in ('r08','r09','r12') and PYTHON_IO.search(text)) or
                (key=='r12' and ASTRO.search(text)) or
                (key in ('r10','r11','r13') and NODE.search(text)))


def fixture_pair(key,paths):
    """Только тест и снимок одного примера; не считать всякий .js или .ts тестом."""
    names=set(paths)
    if key=='r10':
        for p in paths:
            m=re.fullmatch(r'(packages/babel-[\w-]+/tests?/fixtures/.+/)input\.[cm]?[jt]sx?',p)
            if m and any(m[1]+'output.'+ext in names for ext in ('js','ts','jsx','tsx','mjs','cjs','json')):
                return 'babel_input_output'
    if key=='r11':
        for p in paths:
            m=re.fullmatch(r'tests/cases/(?:compiler|conformance)/(?:[^/]+/)*[^/]+\.tsx?',p)
            if m:
                name=p.rsplit('/',1)[1].rsplit('.',1)[0]
                if any('tests/baselines/reference/'+name+'.'+ext in names for ext in ('errors.txt','types','symbols')):
                    return 'ts_case_static_baseline'
    return None

def test_baseline(key,path):
    if key=='r10':
        return re.fullmatch(r'packages/babel-[\w-]+/tests?/fixtures/.+/output\.json',path)
    if key=='r11':
        return re.fullmatch(r'tests/baselines/reference/[^/]+\.(?:errors\.txt|types|symbols)',path)
    return False
