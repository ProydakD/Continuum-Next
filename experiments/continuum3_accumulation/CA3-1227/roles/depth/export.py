"""Локальная сверка и вывод обезличенных квитанций. Не запускает адаптеры."""
from pathlib import Path
import sys
import re

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake as cfg
from common import check, digest, data, durable, emit, sha, filehash, physical, nbytes, rows, load


def take(row, *keys):
    return {k: row[k] for k in keys}


def hid(raw):
    return sha(raw.encode('utf-8'))


def hit(key, text, **fields):
    return dict(id=hid(key), text=hid(text) if text is not None else None, **fields)


def calls(arm, row):
    name, args, reply, tag = (row[k] for k in ('name','args','result','tag'))
    out = take(row, 'i','name','tag','us')
    out.update(request_bytes=len(data(args)), reply_bytes=len(data(reply)),
               request_hash=digest(args), reply_hash=digest(reply))
    check(not isinstance(reply, dict) or 'error' not in reply, 'unsuccessful call')
    if tag == 'binding':
        out.update(initialized=reply['initialized'], folder=reply['kind']=='folder',
                   binding=digest([reply['project_id'],reply['checkout_id']]), watch=reply['watch'])
    elif tag == 'store':
        if arm == 'B':
            out.update(id=hid(args['heading']), confirmed=reply['saved'])
        elif arm == 'C':
            out.update(id=hid(reply['drawer_id']), confirmed=reply['success'] and reply['chunks']==1)
        else:
            out.update(id=hid(reply['task_id']), confirmed=reply['created'] and reply['recorded_state']=='supported')
        out['text'] = hid(args['text' if arm.startswith('D') else 'content'])
    else:
        if 'query' in args:
            out['query'] = args['query']
        if arm.startswith('D'):
            out.update(version=args['version'], conditions=args['conditions'])
        if tag in ('by_id','repeat','at_write','changed_conditions'):
            identifier = {'B':'heading', 'C':'drawer_id'}.get(arm,'task_id')
            out['requested'] = hid(args[identifier])
            expected = {identifier: args[identifier]}
            if arm.startswith('D'):
                expected.update(version=args['version'], conditions=args['conditions'], for_use=True, limit=5)
            check(args == expected, 'direct read options')
        if arm == 'B' and name == 'handoff_search':
            hits = [hit(v['heading'], v['text'], line=v['line']) for v in reply]
        elif arm == 'B':
            heading, *body = reply.strip().splitlines()
            check(heading.startswith('## '), 'invalid handoff header')
            hits = [hit(heading[3:], '\n'.join(body))]
        elif arm == 'C' and name == 'mempalace_search':
            hits = [hit(v['drawer_id'], v['text'], via=v['matched_via'], bm25=v['bm25_score'],
                        similarity=v['similarity'], source=v['source_file']) for v in reply['results']]
        elif arm == 'C':
            hits = [hit(reply['drawer_id'], reply['content'], source=reply['metadata']['source_file'])]
        else:
            ctx = reply['current'] if name == 'continuum_recall' else reply
            check(ctx['for_use'] and ctx['conditions']==args['conditions'] and ctx['version']==args['version'],
                  'context scope mismatch')
            hits = []
            for match in ctx['matches']:
                claim, = match['claims']
                ev, = claim['evidence']
                hits.append(hit(match['task_id'], claim.get('text'), version=match['version'],
                                action=claim['action'], usable=claim['usable'], reasons=claim.get('reasons', []),
                                version_fit=match.get('version_fit'), active=ev['active'],
                                source=ev['source'], sha256=ev['sha256'], project_version=ev['project_version'],
                                evidence_text='text' in ev, truncated=match['truncated']))
            out['cursor'] = ctx.get('cursor')
            out['truncated'] = ctx.get('truncated')
        out['returned'] = len(hits)
        out['hits'] = hits[:5]
    return out


def redact(raw):
    arm = None
    for row in raw:
        ev = row['event']
        out = take(row, 'seq', 'event', 'ns')
        if ev == 'start':
            out.update(take(row,'freeze','python','platform'))
        elif ev == 'opening':
            arm = row['arm']
            out.update(take(row,'phase','point','release','arm','before','version','copy_us','source'))
        elif ev == 'ready':
            out.update(take(row, 'us','tools'))
            if row['status']:
                out['server'] = take(row['status'], 'backend','versions','embedding_device','total_drawers') \
                    if 'total_drawers' in row['status'] else take(row['status'], 'backend','versions')
        elif ev == 'call':
            out.update(calls(arm,row))
        elif ev == 'closed':
            out.update(take(row,'us','after'))
        elif ev == 'sealed':
            out.update(take(row,'name','bytes','physical'))
        elif ev == 'discarded':
            out.update(take(row,'name'))
        elif ev == 'unavailable':
            out.update(take(row,'tag','i'))
        elif ev == 'point':
            out.update(take(row,'k'))
        elif ev == 'finish':
            out['verified'] = digest(row['verified'])
        else:
            raise ValueError('incomplete raw stream')
        yield out


def check_run(run, label):
    check(re.fullmatch('[a-z][a-z0-9]{0,20}', run), 'run')
    check(re.fullmatch('[a-z][a-z0-9]{0,20}', label), 'label')
    base = cfg.PRIVATE / run
    out = cfg.HERE / label
    cfg.verify()
    raw = rows(base/'raw.jsonl')
    sealed = load(base/'commit.json')
    check(filehash(base/'raw.jsonl') == sealed['log'] and raw[-1]['event']=='finish'
          and raw[0]['freeze'] == sealed['freeze'] == filehash(cfg.HERE/'freeze.json'), 'unfinished run')
    for name, state in raw[-1]['verified'].items():
        check(re.fullmatch('R[0-9]+-(?:B|C|D|D10|D0)', name), 'snapshot name')
        desc = physical(base / name)
        check(dict(physical=sha(desc),bytes=nbytes(desc)) == state, 'snapshot drift')
    check(not list(base.glob('probe-*')), 'probe left over')
    report = emit(redact(raw))
    pack = dict(freeze=sealed['freeze'], raw=sealed['log'], raw_bytes=(base/'raw.jsonl').stat().st_size,
                raw_rows=len(raw), events=sha(report), snapshots=digest(raw[-1]['verified']),
                private_bytes=nbytes(physical(base)), exporter=filehash(Path(__file__)))
    for name,body in [('events.jsonl',report),('receipt.json',data(pack)+b'\n')]:
        p = out / name
        if p.exists():
            check(p.read_bytes()==body, 'existing receipt differs')
        else:
            durable(p,body)
    print('LOCAL OK', pack)


if __name__ == '__main__':
    check_run(sys.argv[1], sys.argv[2])
