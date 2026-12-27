from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
gesture = import_module("experiments.tide.156.run")
from pathlib import Path
from tempfile import TemporaryDirectory

def route(store, key, first, last):
    path = []
    for rev in range(first, last + 1):
        packet = store.handoff(key, revision=rev)
        check = packet['verifications'][-1]
        status = next(e['applicability'] for e in packet['evidence'] if e['id'] == check['target'])
        path.append(f"{rev}:{check['target']}={status}")
    return ' → '.join(path)


if __name__ == '__main__':
    prefix = gesture.learn()
    raw = b'items\n237\n'
    with TemporaryDirectory() as tmp:
        store, key = gesture.start(Path(tmp), raw)
        for rev, value in enumerate([raw, b'items\n1\n', raw], 4):
            store.verify_source(key, 'stock', conditions='local', expected_revision=rev,
                                **gesture.measure(prefix, value))
        diff = store.task_diff(key, from_revision=5, to_revision=7)
        store.checkpoint_task(key, 'Review', route(store, key, 5, 7), expected_revision=7)
        reader = lab.Store(Path(tmp) / 'fresh.db', actor='next')
        print(json.dumps(dict(received=reader.handoff(key)['task']['result'],
                              diff_stale='stale' in json.dumps(diff),
                              diff_observations=diff['evidence']), ensure_ascii=False))
