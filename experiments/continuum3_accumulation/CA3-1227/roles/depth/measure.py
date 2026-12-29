"""Одна последовательная серия: снимки только после штатного закрытия адаптера."""
import os
import re
import shutil
import sys
import time
import traceback
from pathlib import Path
from contextlib import contextmanager

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake as cfg
import controls
import dmemory
from common import POINTS, EMPTY, sha, filehash, physical, data, nbytes, load, rows, check, save, digest


def elapsed(start):
    return (time.perf_counter_ns() - start) // 1000


def stamp(path):
    body = physical(path)
    return dict(physical=sha(body), bytes=nbytes(body))


def branch(arm):
    return arm.startswith('D')


def batches(k):
    return [1, 2, k-5, k-4, k]


class Study:
    def __init__(self, run):
        check(re.fullmatch('[a-z][a-z0-9]{0,20}', run), 'run label')
        self.entries, self.plan = cfg.verify()
        self.base = cfg.PRIVATE / run
        self.base.mkdir()
        self.project = self.base / 'register'
        self.project.mkdir()
        self.registry = self.project / cfg.SOURCE
        self.log = self.base / 'raw.jsonl'
        self.identity = None
        self.snapshots = {}
        self.seq = 0

    def event(self, event, **fields):
        with self.log.open('ab') as stream:
            stream.write(data(dict(event=event, seq=self.seq, ns=time.time_ns(), **fields))+b'\n')

    def request(self, tag, i, name, **args):
        t = time.perf_counter_ns()
        try:
            result = self.mem.call(name, args)
        except Exception as exc:
            self.event('exception', tag=tag, i=i, name=name, args=args, error=type(exc).__name__, us=elapsed(t))
            raise
        self.event('call', tag=tag, i=i, name=name, args=args, result=result, us=elapsed(t))
        check(not isinstance(result, dict) or 'error' not in result, 'rejected call: ' + name)
        return result

    @contextmanager
    def session(self, arm, profile, phase, point, release, copy_us, source):
        self.seq += 1
        self.version = self.plan['versions'][str(release)]
        check(filehash(self.registry) == self.version, 'registry version')
        before = stamp(profile) if arm != 'A' else None
        self.event('opening', phase=phase, point=point, release=release, arm=arm,
                   before=before, version=self.version, copy_us=copy_us, source=source)
        print(f'{self.seq:02} {phase} {point} R{release} {arm}', flush=True)
        started = time.perf_counter_ns()
        cls = dmemory.Memory if branch(arm) else controls.Memory
        with cls(arm, directory=self.project, profile=profile, version=self.version,
                 python=cfg.PYTHONS['C' if arm == 'C' else 'D'],
                 weights=cfg.WEIGHTS, template=cfg.TEMPLATE) as self.mem:
            startup = elapsed(started)
            status = self.mem._server.status if arm == 'C' else None
            self.event('ready', us=startup, status=status, tools=[t['name'] for t in self.mem.tools])
            if branch(arm):
                p = self.request('binding', 0, 'continuum_project')
                identity = digest([p['project_id'], p['checkout_id']])
                if self.identity is None:
                    self.identity = identity
                check(identity == self.identity and p['initialized'] == bool(before['bytes']), 'checkout')
            if arm == 'A':
                check(not self.mem.tools and not profile.exists(), 'A created state')
            if arm == 'C' and before['bytes']:
                expected = point if phase != 'write' else max((r for r in cfg.RELEASES if r < release), default=0)
                check(status['total_drawers'] == expected, 'C count at startup')
            yield
            t = time.perf_counter_ns()
        closed = elapsed(t)
        check(list(self.project.iterdir()) == [self.registry] and filehash(self.registry) == self.version,
              'register changed')
        after = stamp(profile) if arm != 'A' else None
        check(arm != 'A' or not profile.exists(), 'A changed')
        self.event('closed', us=closed, after=after)

    def clone(self, source, dest):
        start = time.perf_counter_ns()
        check(not dest.exists() and dest.parent == self.base, 'destination')
        if source:
            before = stamp(source)
            check(before == self.snapshots[source.name], 'parent changed')
            shutil.copytree(source, dest)
            check(stamp(dest) == before == stamp(source), 'copy mismatch')
        else:
            dest.mkdir()
            check(physical(dest) == EMPTY, 'profile not empty')
        return elapsed(start)

    def seal(self, profile):
        self.snapshots[profile.name] = stamp(profile)
        self.event('sealed', name=profile.name, **self.snapshots[profile.name])

    def record(self, arm, e):
        i = e['i']
        check(self.visible[i-1] == dict(pointer=cfg.pointer(e), opened=e['opened'],
                                     subject=e['title'], batch='active'), 'membership')
        content = cfg.note(e, self.version)
        if arm == 'B':
            wr = self.request('store', i, 'handoff_section', heading=e['title'], content=content)
            check(wr['saved'], 'Markdown write')
            return e['title']
        if arm == 'C':
            wr = self.request('store', i, 'mempalace_add_drawer', wing='project',
                              room=e['room'], content=content, source_file=cfg.SOURCE)
            check(wr['success'] and wr['chunks'] == 1, 'drawer write')
            return wr['drawer_id']
        wr = self.request('store', i, 'continuum_remember', title=e['title'], text=content,
                          observation='Active entry confirmed in the local intake register; not a resolution.',
                          source=cfg.SOURCE, conditions=cfg.CONDITION, sha256=self.version,
                          project_version=self.version)
        check(wr['created'] and wr['recorded_state'] == 'supported', 'note write')
        return wr['task_id']

    def lookup(self, arm, case):
        args = dict(query=case['query'])
        i, tag = case['i'], case['kind']
        if arm == 'B':
            return self.request(tag, i, 'handoff_search', **args)
        if arm == 'C':
            return self.request(tag, i, 'mempalace_search', **args, wing='project',
                                limit=5, candidate_strategy='union')
        result = self.request(tag, i, 'continuum_recall', **args, conditions=cfg.CONDITION,
                              version=self.version, limit=5, require_match=True)
        check(arm != 'D0' or not result['current']['matches'], 'D0 contaminated')
        return result

    def read(self, arm, tag, i, key):
        if arm == 'B':
            return self.request(tag, i, 'handoff_read', heading=key)
        if arm == 'C':
            return self.request(tag, i, 'mempalace_get_drawer', drawer_id=key)
        cond = 'archived registry batch' if tag == 'changed_conditions' else cfg.CONDITION
        return self.request(tag, i, 'continuum_context', task_id=key, conditions=cond,
                            version=self.version, for_use=True, limit=5)

    def inspect(self, arm, k, phase, cards, src):
        dest = self.base / f'probe-{k}-{arm}-{phase}'
        if arm == 'A':
            copied = 0
        else:
            copied = self.clone(src, dest)
        with self.session(arm, dest, phase, k, k, copied, src.name if src else None):
            if phase == 'search':
                for case in self.plan['blocks'][str(k)]:
                    if arm == 'A':
                        self.event('unavailable', i=case['i'], tag=case['kind'])
                    else:
                        self.lookup(arm, case)
            else:
                targets = [i for i in batches(k) if i in cards]
                checks = sorted(cards) if k == POINTS[-1] else targets
                for i in checks:
                    self.read(arm, 'by_id', i, cards[i])
                for i in targets:
                    self.read(arm, 'repeat', i, cards[i])
                if branch(arm):
                    self.read(arm, 'changed_conditions', k, cards[k])
        if src:
            check(stamp(src) == self.snapshots[src.name], 'mutated original')
        if arm != 'A':
            check(dest.resolve() == dest and dest.parent == self.base
                  and dest.name.startswith('probe-') and dest.name not in self.snapshots, 'cleanup path')
            shutil.rmtree(dest)
        self.event('discarded', name=dest.name)

    def perform(self):
        self.event('start', freeze=filehash(cfg.HERE/'freeze.json'), run=self.base.name,
                   python=sys.version.split()[0], platform=sys.platform)
        heads = {}
        ids = {arm:{} for arm in cfg.ARMS}
        for k in POINTS:
            ids['D10'] = {}
            heads.pop('D10', None)
            for release in (k-5, k):
                self.registry.write_bytes(cfg.registry(self.entries, release))
                self.visible = rows(self.registry)
                check(len(self.visible) == release, 'visible length')
                base_arms = ['B','C','D'] + (['D10'] if k != POINTS[0] else [])
                for arm in sorted(base_arms, key=lambda a:digest([cfg.SEED,release,'store',a])):
                    path = self.base / f'R{release}-{arm}'
                    parent = heads.get(arm)
                    copied = self.clone(parent, path)
                    first = release - 4 if arm == 'D10' else len(ids[arm])+1
                    with self.session(arm, path, 'write', k, release, copied, parent.name if parent else None):
                        for i in range(first, release + 1):
                            key = self.record(arm, self.entries[i-1])
                            check(i not in ids[arm] and key not in ids[arm].values(), 'reused id')
                            ids[arm][i] = key
                        if branch(arm):
                            for i in (first, release):
                                self.read(arm, 'at_write', i, ids[arm][i])
                    self.seal(path)
                    heads[arm] = path
            if k == POINTS[0]:
                ids['D10'] = ids['D'].copy()
                heads['D10'] = self.base/'R10-D10'
                self.clone(heads['D'], heads['D10'])
                self.seal(heads['D10'])
            heads['D0'] = self.base / f'R{k}-D0'
            self.clone(None, heads['D0'])
            self.seal(heads['D0'])
            for phase in ('search', 'read'):
                arms = cfg.ARMS if phase == 'search' else ['B', 'C', 'D', 'D10']
                for arm in sorted(arms, key=lambda a:digest([cfg.SEED,k,phase,a])):
                    self.inspect(arm, k, phase, ids[arm], heads.get(arm))
            self.event('point', k=k)
        for name, state in self.snapshots.items():
            check(stamp(self.base / name) == state, 'final snapshot changed')
        cfg.verify()
        self.event('finish', verified=self.snapshots)
        save(self.base / 'commit.json', dict(log=filehash(self.log), freeze=filehash(cfg.HERE/'freeze.json'),
                                             size=stamp(self.base)['bytes']))
        print('COMPLETE', self.seq, filehash(self.log))


if __name__ == '__main__':
    driver = Study(sys.argv[1])
    try:
        driver.perform()
    except Exception as exc:
        driver.event('abort', error=type(exc).__name__)
        (driver.base / 'failure.txt').write_bytes(traceback.format_exc().encode('utf-8'))
        raise
