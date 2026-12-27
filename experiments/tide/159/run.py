from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
gesture = import_module("experiments.tide.156.run")
from pathlib import Path
from tempfile import TemporaryDirectory

naive = import_module("experiments.tide.158.run")


def itinerary(store, key, start, end):
    prev = store.handoff(key, revision=start)['verifications']
    events = []
    for rev in range(start + 1, end + 1):
        packet = store.handoff(key, revision=rev)
        checks = packet['verifications']
        if checks[:len(prev)] != prev or len(checks) > len(prev) + 1:
            raise ValueError('ambiguous history')
        if len(checks) > len(prev):
            target = checks[-1]['target']
            state = next(e['applicability'] for e in packet['evidence'] if e['id'] == target)
            events.append(f'{rev}:{target}={state}')
        prev = checks
    return events


if __name__ == '__main__':
    prefix = gesture.learn()
    raw = b'items\n237\n'
    with TemporaryDirectory() as tmp:
        store, key = gesture.start(Path(tmp), raw)
        store.verify_source(key, 'stock', conditions='local', expected_revision=4,
                            **gesture.measure(prefix, raw))
        store.checkpoint_task(key, 'Repeat', 'Initial check', expected_revision=5)
        other = lab.Store(Path(tmp) / 'fresh.db', actor='next')
        other.claim_task(key, expected_revision=6)
        other.verify_source(key, 'stock', conditions='local', expected_revision=7,
                            **gesture.measure(prefix, b'items\n238\n'))
        print(json.dumps(dict(naive=naive.route(other, key, 5, 8),
                              actual=itinerary(other, key, 4, 8)), ensure_ascii=False))
