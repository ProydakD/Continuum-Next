from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from continuum_next import ConflictError, Store

# Изолированный импорт прежней реализации из снимка текущей серии.
bootstrap = """
from pathlib import Path
from continuum_next import Store

for confirmed in (False, True):
    store = Store(Path(f'{confirmed}.db'), actor='tester')
    store.publish_rule('client', 'use client', kind='business', scope='demo', reason='tested',
                       source='client', conditions='local', version='1', project_version='v1',
                       expected_revision=0)
    for version in ('2', '1'):
        args = dict(source='client', conditions='local', reason='review', version=version)
        plan = store.impact(**args)
        if confirmed or version == '2':
            store.impact(**args, confirm=plan['digest'])
    assert plan['restorations']
    print(plan['digest'])
"""
with tempfile.TemporaryDirectory() as scratch:
    snapshot = subprocess.check_output(["git", "archive", "--format=zip", "7b62fb0", "continuum_next"])
    with ZipFile(BytesIO(snapshot)) as files:
        files.extractall(scratch)
    tokens = subprocess.check_output([sys.executable, "-c", bootstrap], cwd=scratch, text=True).splitlines()
    for confirmed, token in zip((False, True), tokens, strict=True):
        store = Store(Path(scratch) / f"{confirmed}.db", actor="tester")
        args = dict(source="client", conditions="local", reason="review", version="1")
        before = store.audit()
        try:
            status = store.impact(**args, confirm=token)["status"]
        except ConflictError:
            status = "conflict"
        print(confirmed, status, store.audit() == before)
        if not confirmed:
            print("new preview", store.impact(**args, confirm=store.impact(**args)["digest"])["status"])
