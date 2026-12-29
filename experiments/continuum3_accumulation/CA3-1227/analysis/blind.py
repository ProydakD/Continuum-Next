"""После фиксации: отделённое представление для двух независимых оценщиков. Не исполнитель."""
from collections import Counter
import json
from pathlib import Path
import random
import re
import secrets
import sys
sys.path.insert(0,'lab')
from common import load,rows,filehash,sha,check,data,save,ms,durable,emit,digest,inventory

BRAND=re.compile(r'(?i)continuum(?:[_ -]next)?(?:_\w+)?|mempalace(?:_\w+)?|handoff(?:[.]md|_\w+)?|markdown|палац(?:е|а)|chroma(?:db)?|chromadb|gpt-6\.3(?:-astra)?|codex|\.codex|(?:\bD(?:10|0)\b)')
ROOT=re.compile(r'(?i)[a-z]:[\\/]+(?:Users|Documents)[^\n"\']*|(?:/Users/|/home/)[^\s"\']+')
PRIVATE_TOKEN=re.compile(r'(?i)\b(?:[a-f0-9]{16,}|(?:[a-f0-9]{8}-)(?:[a-f0-9]{4}-){3}[a-f0-9]{12})\b')
EMAIL=re.compile(r'(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b')
ARM=re.compile(r'(?i)\b(режим|группа|ветка|вариант|arm|group)\s+[ABCD]\b')
DROP={'schema','workspace','project','project_id','checkout_id','wing','drawer_id','chunk_ids','room',
      'conditions_sha256','request_key','history','trust','version','local_id','lease_until','wing_id',
      'project_version','expected_revision','sha256','inputSchema','origin','archive_wings','revision',
      'bm25_score','bm25_backend','similarity','project_root','task_id','room_id','room_name','match_reason',
      'candidate_strategy','path_id','algorithm','history_omitted'}


def clean(s,*,code=False):
    s=EMAIL.sub('[контакт]',ROOT.sub('[путь]',str(s)))
    s=ARM.sub('[группа]',BRAND.sub('[сервис]',s))
    s=PRIVATE_TOKEN.sub(lambda m:'v:'+sha(m.group().encode())[:8],s)
    if code:return s
    s=re.sub(r'(?m)^#{1,6}\s*','',s)
    return s.strip()


def fragments(v):
    if isinstance(v,str) and v.strip():
        if v in ('recheck','exclude','use'):
            yield {'recheck':'перепроверить','use':'допущено','exclude':'отозвано'}[v]
        elif not (len(v)>15 and PRIVATE_TOKEN.fullmatch(v)):
            yield clean(v)
    elif isinstance(v,dict):
        for k,item in v.items():
            if k not in DROP and not k.endswith('_id'):
                yield from fragments(item)
    elif isinstance(v,list):
        for item in v:yield from fragments(item)


def save_excerpt(dest,s):
    if len(s)<850:return s
    h=sha(s.encode())
    path=dest/'fragments'/(h[:28]+'.txt')
    if not path.exists():durable(path,s.encode()+b'\n')
    else:check(path.read_bytes()==s.encode()+b'\n','fragment collision')
    return dict(n=len(s),full=path.relative_to(dest).as_posix(),preview=s[:240]+' … '+s[-120:])


def encode_calls(dest,summary,trace):
    out=[]
    lookup={c['index']:c for c in summary['calls']}
    op={}
    for e in trace:
        b=e['body']
        if e['event']=='request':
            op[b['index']]=b['arguments']
        if e['event']!='response': continue
        i=b['index']
        name=b['name']
        args=op.pop(i)
        value=b['result']
        c=lookup[i]
        check(digest(args)==c['params'] and digest(value)==c['returned'],'unverified action')
        if c['kind'] in ('binding','schema'):continue
        event=dict(n=i,error=c['error'])
        if name in ('read_file','browse'):
            event.update(op='source',path=clean(args.get('path','')),search=clean(args.get('query','')),
                         range=c['range'])
            if 'content' in value:
                event['source']=save_excerpt(dest,clean(value['content'],code=True))
            if 'hits' in value:
                event['hits']=save_excerpt(dest,'\n'.join(' '.join(fragments(v)) for v in value['hits']))
        elif name=='edit_file':
            event.update(op='edit',attempted=save_excerpt(dest,clean(json.dumps(args.get('edits',[]),
                         ensure_ascii=False))),saved=bool(value.get('saved')))
        elif name=='run_checks':
            event.update(op='check',failed=c.get('failed'),custom=save_excerpt(dest,clean(args.get('extra',''),code=True)),
                         output=save_excerpt(dest,'\n'.join(fragments(value))))
        elif c['kind'] in ('read','verify'):
            text='\n'.join(fragments(value))
            event.update(op='note_read',query=clean(args.get('query',args.get('heading',''))),
                         returned=save_excerpt(dest,text))
            if c['actions']:
                a=c['actions']
                event.update(eligible=a.get('use',0),needs_verification=a.get('recheck',0),withdrawn=a.get('exclude',0))
        elif c['kind'] in ('write','update','lifecycle'):
            params=args.get('arguments',args)
            body={k:v for k,v in params.items() if k not in DROP and k not in ('operation','source_file')}
            material='\n'.join(fragments(body))
            event.update(op='note_write' if material else 'note_service',payload=save_excerpt(dest,material),
                         receipt=c['write_receipt'])
            if c['error']:event['reason']=save_excerpt(dest,'\n'.join(fragments(value)))
        else:raise ValueError('action not covered')
        out.append(event)
    check(not op,'unmatched evidence')
    return out


class Cards:
    def __init__(self,run):
        self.run=run
        config=load(Path('reg')/run/'design.json')
        self.mode=config['mode']
        self.entries={}
        if self.mode=='historical':
            import importlib
            paths=Path('roles')/('probes_'+config['projects'][0])
            self.entries={(e['step'],e['slot']):e for e in rows(Path('private')/('locked-'+run)/'entries.jsonl')}
            sys.path.insert(0,str(paths.resolve()))
            self.mod=importlib.import_module('probes')
            check(Path(self.mod.__file__).resolve().parent==paths.resolve(),'different provider')
    def get(self,p):
        t,s=p['step'],p['slot']
        if self.mode=='historical':
            e=self.entries[t,s]
            task=(self.mod.describe(e['key'])['task'] if s else e['prompt'])
            return task,e['ancestors'],e.get('link',''),e.get('contract','')
        root=Path('private/oracle')
        case=(root/'cases'/f'{t:03}-{s}' if self.mode=='dev' else root/'controls'/self.mode)
        info=load(case/'meta.json')
        return (case/'task.txt').read_bytes().decode(),info.get('ancestor_steps',[]),info.get('basis',''),info.get('expected_behavior','')


def build(run,pair,dest):
    root=Path('export')/run
    inputs=rows(root/'primary.jsonl')
    plan={r['id']:r for r in rows(Path('reg')/run/'plan.jsonl')}
    check(set(r['id'] for r in inputs)==set(pair),'registration drift')
    check(load(root/'attestation.json')['prefix_sha256']==sha(emit(inputs)),'unsealed source')
    supplements=({v['id']:v['value'] for v in rows(root/'s1.jsonl')} if run=='dev1' else {})
    signals={v['id']:v for v in rows(root/'lineage.jsonl')}
    check(set(signals)==set(pair),'missing origin map')
    cards=Cards(run)
    main={(p['step'],p['arm']):p['id'] for p in plan.values() if p['role']=='main'}
    index=[]
    for r in inputs:
        pid=r['id']
        p=plan[pid]
        alias=pair[pid]
        loc=Path(r['source'])
        t,s=p['step'],p['slot']
        parent=p['parent']
        chain={}
        while parent:
            q=plan[parent]
            check(q['role']!='probe' and q['step'] not in chain and parent in pair,'broken ancestry')
            chain[q['step']]=parent
            parent=q['parent']
        if p['arm']=='A':
            chain={i:main[i,'A'] for i in range(1,t+int(s>0))}
        question,ancestors,basis,expectation=cards.get(p)
        check(sha(question.encode())==p['task'],'changed visible requirement')
        extra=([15] if run=='dev1' and t==25 and s==6 else [])
        links=[]
        for a in dict.fromkeys(ancestors+extra):
            ref=plan[main[a,'A']]
            prior=chain.get(a)
            task=cards.get(ref)[0]
            check(sha(task.encode())==ref['task'] and a<=t,'wrong linked content')
            origins=[x for x in signals[pid]['hits'] if x['tag']=='prior' and x['step']==a]
            links.append(dict(age=t-a,prior=pair[prior] if prior else None,task=clean(task),
                              additional=a in extra,incoming_marker=a in signals[pid]['origin_steps'],
                              returned=sorted(set(x['call'] for x in origins)),
                              with_body=sorted(set(x['call'] for x in origins if x['text_bytes']))))
        for name in ('patch.diff','trace.jsonl'):
            check(filehash(loc/name)==r['artifacts'][name],'changed receipts')
        check(digest(load(loc/'response.json'))==r['response_sha256'],'response drift')
        response=load(loc/'response.json')
        final=response['final'].get('final')
        scope='control' if cards.mode in ('refusal','warmup') else 'work'
        proposal=(loc/'patch.diff').read_bytes().decode()
        # Отдельные оценки состояния и приёмки. Не подсказывать причину.
        item=dict(id=alias,scope=scope,task=clean(question),basis=clean(basis),contract=clean(expectation),
                  opportunities=links,status=r['judgment']['status'],accepted=r['judgment']['success'],
                  supplement=supplements.get(pid),patch=clean(proposal,code=True),final=clean(final) if final else None,
                  evidence=encode_calls(dest,r,rows(loc/'trace.jsonl')))
        out=dest/'evidence'/(alias+'.json')
        if out.exists():check(load(out)==item,'partial mask differs')
        else:save(out,item)
        index.append(dict(id=alias,scope=scope,file=out.relative_to(dest).as_posix(),sha256=filehash(out)))
    return index


def main(name,runs):
    check(all(re.fullmatch(r'[a-z0-9]+',v) for v in runs+[name]),'unsafe scope')
    path=Path('private/mask-key')/(name+'.json')
    dest=Path('private/masked')/name
    check(not (dest/'SHA256SUMS').exists(),'closed')
    key={}
    if not path.exists():
        for run in runs:
            key[run]={r['id']:secrets.token_hex(10) for r in rows(Path('export')/run/'primary.jsonl')}
        save(path,key)
    key=load(path)
    check(set(key)==set(runs),'key scope')
    index=[]
    for run in runs:index.extend(build(run,key[run],dest))
    index.sort(key=lambda i:i['id'])
    check(len(index)==len(set(i['id'] for i in index)),'duplicate alias')
    if (dest/'index.jsonl').exists():check(rows(dest/'index.jsonl')==index,'partial index differs')
    else:durable(dest/'index.jsonl',emit(index))
    content=inventory(dest)
    for rel in content:
        t=(dest/rel).read_bytes().decode()
        for exp in (BRAND,ROOT,ARM,EMAIL):
            m=exp.search(t)
            check(not m,f'scrub required: {rel}, rule={exp.pattern[:14]}')
    durable(dest/'SHA256SUMS',''.join(f'{h}  {f}\n' for f,h in sorted(content.items())).encode())
    save(Path('journal')/('mask-'+name+'.json'),dict(ms=ms(),aliases=len(index),key=filehash(path),
               inventory=filehash(dest/'SHA256SUMS'),protocol=filehash('reg/judging.md'),
               sources={r:filehash('export/'+r+'/primary.jsonl') for r in runs},projector=filehash(__file__)))
    print('masked',len(index),'files',len(content),'signed',filehash(dest/'SHA256SUMS'))


if __name__=='__main__':main(sys.argv[1],sys.argv[2:])
