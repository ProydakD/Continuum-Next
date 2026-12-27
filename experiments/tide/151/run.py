"""Получать реальные принятые пакеты демо, не касаясь рабочего профиля."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from continuum_next import demo
from continuum_next.ledger import Ledger
from continuum_next.store import Store


def capture(scenario=demo.scenario):
    batches = []
    original = Store.checkpoint_task

    def record(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        if kwargs.get('entries'):
            batches.append(deepcopy(kwargs['entries']))
        return result

    with TemporaryDirectory() as root, patch.object(Store, 'checkpoint_task', record):
        scenario(Path(root) / 'lab.db')
    return batches


def states(*batches):
    ledger = Ledger()
    for rev, batch in enumerate(batches, 1):
        ledger.publish(batch, 'replay', rev)
    return {key: value['state'] for key, value in ledger.assess().items()}


if __name__ == '__main__':
    first, second = capture()
    signs = [r['stance'] for r in first if r['kind'] == 'evidence']
    assumed = deepcopy(second)
    if len(signs) >= 2 and len(set(signs)) == 1:
        assumed[0]['stance'] = signs[0]
    print(json.dumps(dict(history=signs, manual=states(first, second),
                          habit=states(first, assumed))))
