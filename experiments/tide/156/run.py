from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory


def learn():
    with TemporaryDirectory() as tmp:
        history = lab.demo.export_scenario(Path(tmp) / 'history.db')['verifications']
    prefixes = set()
    for check, value in zip(history, (16, 15), strict=True):
        sample = f'items\n{value}\n'.encode()
        if (check['sha256'] != sha256(sample).hexdigest()
                or not check['reason'].endswith(str(value))):
            return None
        prefixes.add(check['reason'][:-len(str(value))])
    return prefixes.pop() if len(prefixes) == 1 else None


def measure(prefix, raw):
    import re
    match = re.fullmatch(rb'items\n(0|[1-9][0-9]*)\n', raw)
    if not match or not prefix:
        return None
    return dict(sha256=sha256(raw).hexdigest(), reason=prefix + match[1].decode())


def start(root, sample):
    store = lab.Store(root / 'fresh.db', actor='author')
    key = store.create_task('Inventory', 'Compare', 'Count')['id']
    store.claim_task(key, expected_revision=1)
    store.checkpoint_task(key, 'Review', 'Recorded', expected_revision=2, entries=[
        dict(kind='claim', id='count', text='Stock matches'),
        dict(kind='evidence', id='stock', claim='count', stance='supports', text='Initial',
             source='inventory', conditions='local', sha256=sha256(sample).hexdigest())])
    auditor = lab.Store(root / 'fresh.db', actor='reviewer')
    auditor.claim_task(key, expected_revision=3)
    return auditor, key


if __name__ == '__main__':
    prefix = learn()
    seen = []
    with TemporaryDirectory() as tmp:
        store, key = start(Path(tmp), b'items\n237\n')
        for rev, raw in enumerate([b'items\n237\n', b'items\n0\n'], 4):
            task = store.verify_source(key, 'stock', conditions='local', expected_revision=rev,
                                       **measure(prefix, raw))
            result = store.verification_result(task, 'stock')
            seen.append([result['verification']['reason'], result['applicability']])
    print(json.dumps(dict(results=seen, refused=measure(prefix, b'qty\n0\n') is None),
                     ensure_ascii=False))
