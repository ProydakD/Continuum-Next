from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
gesture = import_module("experiments.tide.156.run")
from pathlib import Path
from tempfile import TemporaryDirectory

def replay(policy):
    raw = b'items\n237\n'
    sample = gesture.measure(gesture.learn(), raw)
    with TemporaryDirectory() as tmp:
        store, key = gesture.start(Path(tmp), raw)
        previous = None
        for rev, conditions in enumerate(['local', 'remote'], 4):
            identity = (sample['sha256'], conditions)[:policy]
            if policy and identity == previous:
                continue
            store.verify_source(key, 'stock', conditions=conditions, expected_revision=rev, **sample)
            previous = identity
        packet = store.handoff(key)
        return [packet['evidence'][0]['applicability'], len(packet['verifications'])]


if __name__ == '__main__':
    print(json.dumps(dict(manual=replay(0), digest=replay(1), scoped=replay(2))))
