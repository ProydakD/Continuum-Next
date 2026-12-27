from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
gesture = import_module("experiments.tide.156.run")
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import ConflictError

history = import_module("experiments.tide.159.run")


def draft(store, key, start, end, prefix):
    if not prefix:
        return None
    events = history.itinerary(store, key, start, end)
    if not events:
        return None
    return dict(result=' → '.join(events), expected_revision=end)


def send(store, key, next_step, form):
    return store.checkpoint_task(key, next_step, **form)


if __name__ == '__main__':
    prefix = gesture.learn()
    raw = b'items\n91\n'
    with TemporaryDirectory() as tmp:
        store, key = gesture.start(Path(tmp), raw)
        store.verify_source(key, 'stock', conditions='local', expected_revision=4,
                            **gesture.measure(prefix, raw))
        cold = draft(store, key, 4, 5, None)
        first = draft(store, key, 4, 5, prefix)
        store.verify_source(key, 'stock', conditions='remote', expected_revision=5,
                            **gesture.measure(prefix, b'items\n92\n'))
        try:
            send(store, key, 'Recount', first)
        except ConflictError:
            refused = True
        else:
            refused = False
        form = draft(store, key, 4, 6, prefix)
        control = ' → '.join(history.itinerary(store, key, 4, 6))
        send(store, key, 'Recount', form)
        reader = lab.Store(Path(tmp) / 'fresh.db', actor='next')
        task = reader.handoff(key)['task']
        claimed = reader.claim_task(key, expected_revision=7)
        print(json.dumps(dict(cold_hidden=cold is None, stale_refused=refused,
                              next_step=task['next_step'], received=task['result'],
                              same_as_fixed=control == task['result'],
                              saved_vs_manual=len(task['result']), claimed_revision=claimed['revision']),
                         ensure_ascii=False))
