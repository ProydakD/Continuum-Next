"""D1 — автономная проверка API установленного пакета. Входы полностью синтетические."""
import sys, os, subprocess as sp, json, tempfile, hashlib, traceback, shutil
import threading, queue, importlib.metadata as md
from fractions import Fraction
from pathlib import Path
import continuum_next as cn
from continuum_next import Store

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
PY = Path(sys.executable)
BASE = LAB/"env260/Scripts/python.exe"
FIX = LAB/"installed-fix261/Scripts/python.exe"
BARE = LAB/"plain-candidate270/Scripts/python.exe"
PLAN = '89ac2e4e85c153a8c872dfea44f31e175b70b243bcde77a3cfdbe9b0ba438c98'
SNAP = 'fd78857f7297ff23bdaa55fc8c87f808943b4770ac4708d4c46450b4b1176262'
WHEEL = 'be0568976ed317eab508098385e583b6dd50b80367e722d7e2d648827c283168'
FLAGS = ['-I','-B','-X','utf8']
TARGET = dict(version='r17',conditions='fog')
SCOPE = 'lighthouse'
H = ['drift','frost','loop']
TRACE, CHECKS = [], []
def dump(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str)
def save(p,obj):
    p.write_bytes((dump(obj)+'\n').encode())
    return p
def sha(x):
    return hashlib.sha256(x if isinstance(x,bytes) else x.read_bytes()).hexdigest()
def check(case, expected, actual, detail=None):
    ok = expected == actual
    CHECKS.append(dict(case=case,ok=ok,expected=expected,actual=actual,detail=detail))
    if not ok: print('FAIL',dump(CHECKS[-1])[:900],flush=True)
def blocked(case,call,types=(ValueError,cn.ConflictError)):
    try: result = call()
    except types as e: check(case,True,True,dict(exception=type(e).__name__,reason=str(e)));return
    check(case,True,False,result)
def command(args,stdin=None,expect=0):
    argv=list(map(str,args))
    r=sp.run(argv,input=stdin,encoding='utf-8',capture_output=True,timeout=60)
    TRACE.append(dict(argv=argv,rc=r.returncode,stdout_sha=sha(r.stdout.encode()),stderr=r.stderr[:600]))
    if r.returncode!=expect: raise RuntimeError([argv,r.returncode,r.stdout[:400],r.stderr[:400]])
    return r.stdout
def sub(py,*args):
    return json.loads(command([py,*FLAGS,HERE/'acceptance.py',*args]))
def wd(name):
    p=Path.cwd()/name
    p.mkdir()
    return p
def write_watch(p,sources):
    rows=[dict(kind='file',path=loc,source=source,conditions='fog') for source,loc in sources.items()]
    return save(p/'watch.json',dict(workspace='lab',sources=rows))
def store(p,actor='optic',read=False,watch=True):
    w=p/'watch.json'
    return Store(p/'task.db',watch=w if watch and w.exists() else None,actor=actor,create=not read)
def create(db,title='Lighthouse recorder',v='r17',req=None,ws='lab'):
    key=db.create_task(title,'Check lens','Inspect lamp',version=v,required_conclusions=req,workspace=ws)['id']
    db.claim_task(key,expected_revision=1,workspace=ws)
    return key
def put(db,k,entries,ws='lab',release=False):
    rev=db.get_task(k,workspace=ws)['revision']
    return db.checkpoint_task(k,'Inspect lamp','Logged measurements',expected_revision=rev,entries=entries,release=release,workspace=ws)
def claim(h,scope=SCOPE,**kw):
    return dict(kind='claim',id=h,text='Cause '+h,scope=scope,**kw)
def ev(i,h,src,pos=True,cond='fog',raw=None,**kw):
    ident=dict(version='meter-v4') if raw is None else dict(sha256=sha(raw))
    return dict(kind='evidence',id=i,claim=h,text='Synthetic register '+i,stance='supports' if pos else 'contradicts',
                source=src,conditions=cond,**ident,**kw)
def exp(e,h='frost',hs=H,time=7,cost=3,risk=2,**kw):
    return dict(kind='experiment',id=e,text='Observe '+e,hypotheses=hs,seconds=time,cost=cost,risk=risk,
                outcomes=[dict(id='bright',excludes=[x for x in hs if x!=h]),dict(id='dim',excludes=[h])],**(TARGET|kw))
def trial(i,e,h,src,ok,hs=H,raw=None,status='observed',evidence=True,**kw):
    a=dict(kind='attempt',id='try.'+i,text='Read '+src,hypotheses=hs,seconds=1,cost=1,status=status,
           source=src,experiment=e,retry_when='Restore meter',result='Excellent' if not ok else 'Fault',**(TARGET|kw))
    if status!='observed': return [a]
    a['outcome']='bright' if ok else 'dim'
    if not evidence: return [a]
    a['evidence_id']='reading.'+i
    return [ev(a['evidence_id'],h,src,ok,cond=a['conditions'],raw=raw),a]
def mapping(k,e,m):
    return dict(task_id=k,experiment=e,method='sensor.'+m,hit=['bright'],miss=['dim'])
def policy(k,bindings=(),confirmations=()):
    return dict(task_id=k,scope=SCOPE,workspace='lab',bindings=list(bindings),confirmations=list(confirmations),**TARGET)
def read(db,k,pol=None,obj='note_rank',**kw):
    return db.recommend(k,objective=obj,policy=pol,**(TARGET|kw))

def history(p,rows=None,watch=False,equal=False):
    if rows is None: rows=[('zulu',True),('zulu',False),('zulu',False),('alfa',True),('alfa',True),('alfa',False),('alfa',False)]
    if watch:
        for i in range(len(rows)): (p/f'meter{i}').write_bytes(str(i).encode())
        write_watch(p,{f'probe.{i}':f'meter{i}' for i in range(len(rows))})
    db=store(p)
    k=create(db)
    put(db,k,[claim(h) for h in H]+[exp('zulu') if equal else exp('zulu',time=2,cost=1,risk=1),exp('alfa')])
    old=create(db,'Calibration')
    links=[mapping(k,m,m) for m in ['zulu','alfa']]
    samples=[]
    for i,row in enumerate(rows):
        m,hit,*options=row
        options=options[0] if options else {}
        hs=[f'signal{i}',f'noise{i}']
        e=f'cal{i}'
        src=options.get('src',f'probe.{i}')
        links.append(mapping(old,e,m))
        put(db,old,[claim(h,scope=options.get('scope',SCOPE)) for h in hs]+[exp(e,hs[0],hs,**options.get('params',{}))])
        raw=str(i).encode() if watch else None
        samples.append(trial(str(i),e,hs[0],src,hit,hs,raw,status=options.get('status','observed'),
                             evidence=options.get('evidence',True),**options.get('params',{})))
    return db,k,old,policy(k,links),samples
def direct(p,count=2):
    vals={'drift':b'0','loop':b'0','frost':b'1'}
    for h,v in vals.items(): (p/h).write_bytes(v)
    write_watch(p,{'beam.'+h:h for h in H})
    db=store(p)
    k=create(db,req=['frost'])
    put(db,k,[claim(h) for h in H]+[exp('scan.'+h,h) for h in H])
    for h in ['loop','drift','frost'][:count]:
        if h=='frost': (p/h).write_bytes(b'0')
        actual=(p/h).read_bytes()
        put(db,k,trial(h,'scan.'+h,h,'beam.'+h,actual==b'1',raw=actual))
    pol=policy(k,[mapping(k,'scan.'+h,h) for h in H],
               [dict(experiment='scan.frost',outcome='bright',hypothesis='frost')])
    return db,k,pol

def isolated():
    os.environ.update(HOME=str(Path.cwd()),USERPROFILE=str(Path.cwd()),TEMP=str(Path.cwd()),TMP=str(Path.cwd()))
    tempfile.tempdir=str(Path.cwd())

def cli(p):
    args=[str(PY),*FLAGS,'-m','continuum_next','--json','--db',str(p/'task.db')]
    if (p/'watch.json').exists(): args+=['--watch',str(p/'watch.json')]
    return args

class Stdio:
    def __init__(self,p):
        self.argv=cli(p)+['serve']
    def _send(self,method,params,notify=False):
        self.n+=1
        msg=dict(jsonrpc='2.0',method=method,params=params)
        if not notify:msg['id']=self.n
        self.proc.stdin.write(dump(msg)+'\n');self.proc.stdin.flush()
        if notify:return
        while True:
            payload=self.q.get(timeout=45)
            if not payload: raise RuntimeError(('MCP EOF',self.proc.poll()))
            r=json.loads(payload)
            if r.get('id')==self.n:break
        if 'error' in r:raise RuntimeError(('MCP',r['error']))
        return r['result']
    def call(self,name,args):
        r=self._send('tools/call',dict(name=name,arguments=args))
        err=r.get('isError',False)
        content=r.get('structuredContent')
        if content is None and not err:content=json.loads(r['content'][0]['text'])
        TRACE.append(dict(tool=name,args=args,isError=err,result_sha=sha(dump(content).encode()),error=r.get('content') if err else None))
        return err,content
    def __enter__(self):
        self.q=queue.Queue();self.n=0
        self.proc=sp.Popen(self.argv,encoding='utf-8',stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.PIPE)
        def lines():
            for line in self.proc.stdout:self.q.put(line)
            self.q.put(None)
        threading.Thread(target=lines,daemon=True).start()
        try:
            r=self._send('initialize',dict(protocolVersion='2025-06-18',capabilities={},clientInfo=dict(name='D1',version='1')))
            self._send('notifications/initialized',{},True)
            tools={t['name'] for t in self._send('tools/list',{})['tools']}
            check('I.stdio.tools',True,{'continuum_next_step','continuum_recommend'}<=tools,r.get('protocolVersion'))
        except Exception:
            self.__exit__();raise
        return self
    def __exit__(self,*args):
        self.proc.stdin.close()
        try: rc=self.proc.wait(timeout=20)
        except sp.TimeoutExpired:self.proc.kill();self.proc.wait();raise
        TRACE.append(dict(argv=self.argv,rc=rc,stderr=self.proc.stderr.read()[:500]))
        check('I.stdio.exit',0,rc)

def parity(case,p,db,k,opts,server,bad=False):
    key='recommend' if k else 'next_step'
    args=cli(p)+[key.replace('_','-'),k or opts['query']]
    for name,value in opts.items():
        if name=='query' or value is False:continue
        if name=='policy':value=save(p/'policy.json',value)
        option='--'+name.replace('_','-')
        args.append(option)
        if value is not True: args.append(str(value))
    mcp_args=opts|({'task_id':k} if k else {})
    call=lambda: db.recommend(k,**opts) if k else db.next_step(**opts)
    if bad:blocked('I.'+case+'.python',call)
    else:py=call()
    out=command(args,expect=2 if bad else 0)
    err,remote=server.call('continuum_'+key,mcp_args)
    check('I.'+case+'.mcp_error',bad,err)
    if not bad:
        for channel,response in [('cli',json.loads(out)),('stdio',remote)]:
            check('I.'+case+'.'+channel,True,py==response,dict(source_sha=sha(dump(py).encode()),choice=py.get('recommended'),reason=py.get('reason'),difference=None if py==response else [py,response]))
    else:check('I.'+case+'.cli',2,2,out[:300])

def rank_test():
    for name,expected,times,costs in [('stable','zulu',[7,7,7],[3,3,3]),('cost','kilo',[2,1,7],[4,2,1]),('time','alfa',[7,2,8],[3,3,3])]:
        p=wd('tie'+name);db=store(p);k=create(db)
        put(db,k,[claim(h) for h in H]+[exp(e,time=t,cost=c) for e,t,c in zip(['zulu','alfa','kilo'],times,costs)])
        a=read(db,k)
        check('N0.'+name,[expected,['1/2']*3],[a['recommended'],[r['estimate'] for r in a['ranked']]],a['tie_breaker'])
        check('N0.repeat.'+name,True,read(store(p,read=True),k)==a)
    p=wd('other_task')
    db,k,old,pol,s=history(p,equal=True)
    opt=TARGET|dict(objective='note_rank',policy=pol,compare_history=True)
    a=db.recommend(k,**opt)
    put(db,old,sum(s,[]))
    before=db.audit()
    b=db.recommend(k,**opt)
    check('N1.history_only',['zulu','alfa','zulu',True,True,True],
          [a['recommended'],b['recommended'],b['history_effect']['without_attempts'],b['history_effect']['choice_changed'],
           a['head']==b['head'],a['snapshot']!=b['snapshot']],b)
    check('N1.exact',[['alfa',2,4,'3/6'],['zulu',1,3,'2/5']],[[r[f] for f in ('id','hits','sources','estimate')] for r in b['ranked']])
    check('N1.all_used',7,sum(r['used'] for r in b['observations']))
    raw={'zulu':(1,3),'alfa':(2,4)}
    exact={m:Fraction(1+h,2+n) for m,(h,n) in raw.items()}
    check('N1.fraction',max(exact,key=exact.get),b['recommended'],{m:str(n) for m,n in exact.items()})
    check('N1.redaction',False,any(w in dump(b) for w in ['Excellent','Fault','probe.0','Synthetic register']))
    check('N1.compare_no_duplicate',b['ranked'],read(db,k,pol)['ranked'])
    with Stdio(p) as server:
        parity('history',p,db,k,opt,server)
        parity('history_changed',p,db,k,opt|dict(snapshot=a['snapshot']),server,True)
        parity('bad_objective',p,db,k,TARGET|dict(objective='invalid'),server,True)
        parity('defaults',p,db,k,TARGET,server)
    check('N1.no_writes',before,db.audit())
    # Повтор того же измерителя даёт один голос.
    duplicates=[('alfa',True,dict(src='same'))]*5
    db,k,old,pol,s=history(wd('duplicate'),duplicates)
    put(db,old,sum(s,[]));b=read(db,k,pol)
    check('N1.duplicates',[1,1,'2/3',1],[b['ranked'][0]['hits'],b['ranked'][0]['sources'],b['ranked'][0]['estimate'],sum(o['used'] for o in b['observations'])],[o['reason'] for o in b['observations']])

def exclude_test():
    cases=[dict(scope='shore'),dict(params=dict(version='r18')),dict(params=dict(conditions='clear')),
           dict(status='failed'),dict(evidence=False),dict(status='inconclusive'),{},{}]
    db,k,old,pol,s=history(wd('ineligible'),[('alfa',True,q) for q in cases])
    s[7][0]['stance']='contradicts'
    put(db,old,sum(s,[])+[dict(kind='withdraw',target='reading.6',reason='Wrong lamp')])
    b=read(db,k,pol)
    check('N2.no_votes',['zulu',0,0,0],[b['recommended'],sum(x['sources'] for x in b['ranked']),sum(x['used'] for x in b['observations']),sum(not x['reason'] for x in b['observations'])],[x['reason'] for x in b['observations']])
    blocked('N2.workspace_mismatch',lambda:read(db,k,pol|dict(workspace='shore')))
    foreign=create(db,'Other',ws='shore')
    blocked('N2.foreign_task',lambda:read(db,k,pol|dict(bindings=pol['bindings']+[mapping(foreign,'alfa','alfa')])),(ValueError,cn.ConflictError,KeyError))
    db,k,old,pol,s=history(wd('conflict'),[('alfa',True),('alfa',False,{'src':'probe.0'})])
    put(db,old,sum(s,[]));b=read(db,k,pol)
    check('N2.conflict',[None,'source_conflict',0],[b['recommended'],b['reason'],sum(x['used'] for x in b['observations'])])
    db,k,old,pol,s=history(wd('notlinked'),[])
    put(db,old,[claim(h) for h in H]+[exp('alfa')]+trial('prior','alfa','frost','other',True))
    b=read(db,k,pol)
    check('N2.identical_text_no_mapping',['zulu',0],[b['recommended'],sum(r['sources'] for r in b['ranked'])])
    # Изменённый внешний источник инвалидирует продолжение даже при том же журнале.
    p=wd('changed')
    db,k,old,pol,s=history(p,[('alfa',True)],watch=True)
    put(db,old,sum(s,[]));before=db.audit();a=read(db,k,pol)
    (p/'meter0').write_bytes(b'changed')
    blocked('N3.stale_snapshot',lambda:read(db,k,pol,snapshot=a['snapshot']))
    b=read(db,k,pol)
    check('N3.watch',['alfa','zulu',True,True],[a['recommended'],b['recommended'],before==db.audit(),a['snapshot']!=b['snapshot']],b['observations'])

def limits_test():
    p=wd('edge')
    db,k,old,pol,s=history(p,[('alfa',True)])
    put(db,old,sum(s,[]))
    for arg,lim in [('max_seconds',7),('max_cost',3),('max_risk',2)]:
        for diff,choice in [(0,'alfa'),(-1,'zulu')]:
            b=read(db,k,pol,**{arg:lim+diff},compare_history=True)
            check(f'N3.{arg}.{lim+diff}',choice,b['recommended'],b['skipped'])
    put(db,k,trial('stall','alfa','frost','failed',True,status='failed'))
    check('N3.retry_unapproved','zulu',read(db,k,pol)['recommended'])
    check('N3.retry_allowed','alfa',read(db,k,pol,retry_failed=['try.stall'])['recommended'])
    check('N3.retry_still_limited','zulu',read(db,k,pol,retry_failed=['try.stall'],max_cost=2)['recommended'])
    blocked('N3.bad_retry',lambda:read(db,k,pol,retry_failed=['try.missing']))
    # Длинный пакет, более двух страниц реальных наблюдений.
    p=wd('long')
    db,k,old,pol,s=history(p,[('alfa',i%3!=0) for i in range(90)])
    for i in range(0,len(s),15):put(db,old,sum(s[i:i+15],[]))
    r=read(db,k,pol);snap=r['snapshot']
    seen=[];sizes=[]
    for _ in range(100):
        sizes.append(len(dump(r).encode()))
        seen.extend(x['attempt'] for x in r['observations'])
        if r['next_offset'] is None:break
        r=read(db,k,pol,snapshot=snap,offset=r['next_offset'])
    first=read(db,k,pol)
    check('N3.pages',[True,True,90,90,'61/92','alfa'],[len(sizes)>1,max(sizes)<=24576,len(seen),len(set(seen)),first['ranked'][0]['estimate'],first['recommended']],sizes)
    blocked('N3.changed_limits',lambda:read(db,k,pol,snapshot=snap,offset=first['next_offset'],max_cost=2))
    blocked('N3.changed_environment',lambda:read(db,k,pol,snapshot=snap,offset=first['next_offset'],conditions='clear'))

def direct_test():
    p=wd('solo')
    db,k,pol=direct(p)
    before=db.audit()
    on=dict(direct_confirmation=True)
    mirror,mirror_key,mirror_map=direct(wd('no_attempts'),count=0)
    put(mirror,mirror_key,[ev('reading.'+h,h,'beam.'+h,False,raw=b'0') for h in ('loop','drift')])
    for obj in ['score','note_rank','one_probe']:
        mirror_r=read(mirror,mirror_key,mirror_map,obj=obj,**on)
        check('D0.'+obj+'.control',[None,'review_sources'],[mirror_r['recommended'],mirror_r['reason']])
        a=read(db,k,pol,obj=obj)
        b=read(db,k,pol,obj=obj,**on,compare_history=True)
        check('D0.'+obj+'.off',None,a['recommended'],a['reason'])
        check('D0.'+obj+'.on',['direct_observation_required','frost','scan.frost','bright',False,['frost'],'proposed'],
              [b['reason'],b.get('target'),b['recommended'],b.get('required_outcome'),b['verified'],b['remaining_hypotheses'],b['hypothesis_states']['frost']],b if obj=='note_rank' else None)
        for arg,threshold in [('max_seconds',7),('max_cost',3),('max_risk',2)]:
            for n in (0,threshold-1,threshold):
                r=read(db,k,pol,obj=obj,**on,compare_history=True,**{arg:n})
                check(f'D1.{obj}.{arg}.{n}',[None,arg,None] if n<threshold else ['scan.frost','direct_observation_required',mirror_r['recommended']],
                      [r['recommended'],r['reason'],r['history_effect']['without_attempts']],r['skipped'])
    check('D0.not_usable',[],db.select(k,['frost'],**TARGET)['included'])
    check('D0.not_verified',False,db.get_task(k).get('completion')=='verified')
    with Stdio(p) as server:
        args=TARGET|dict(policy=pol,objective='note_rank',direct_confirmation=True,compare_history=True)
        parity('direct',p,db,k,args,server)
        parity('blocked',p,db,k,args|dict(max_cost=2),server)
        parity('wrong_scope',p,db,k,args|dict(policy=pol|dict(workspace='shore')),server,True)
        snap=read(db,k,**{'pol':pol},**on)['snapshot']
        (p/'loop').write_bytes(b'1')
        parity('watch_change',p,db,k,TARGET|dict(objective='note_rank',policy=pol,snapshot=snap,**on),server,True)
        parity('watch_review',p,db,k,args,server)
    r=read(db,k,pol,**on)
    check('D1.watch.source',[None,True],[r['recommended'],'review' in r['reason']],r['reason'])
    check('D0.readonly',before,db.audit())

def negative_test():
    p=wd('badmap')
    db,k,pol=direct(p)
    on=dict(direct_confirmation=True)
    m=pol['confirmations'][0]
    for name,value in [('absent',[]),('wrong_outcome',[m|dict(outcome='dim')]),('unknown',[m|dict(outcome='missing')]),
                       ('wrong_target',[m|dict(hypothesis='loop')]),('ambiguous',[m,m|dict(hypothesis='loop')])]:
        try:r=read(db,k,pol|dict(confirmations=value),**on)
        except ValueError as e:check('D1.map.'+name,True,bool(str(e)),str(e));continue
        check('D1.map.'+name,[None,True],[r['recommended'],bool(r['reason'])],r['reason'])
    for n in (1,3):
        db,k,pol=direct(wd('count'+str(n)),count=n)
        r=read(db,k,pol,**on)
        check('D1.remaining.'+str(3-n),[3-n,False],[len(r['remaining_hypotheses']),r['reason']=='direct_observation_required'],r['reason'])
    for target in ['reading.drift','scan.frost','try.loop']:
        db,k,pol=direct(wd('retract_'+target))
        put(db,k,[dict(kind='withdraw',target=target,reason='Wrong calibration')])
        r=read(db,k,pol,**on)
        check('D1.withdraw.'+target,False,r['reason']=='direct_observation_required',r['reason'])
    for status in ('failed','inconclusive'):
        db,k,pol=direct(wd('attempt_'+status))
        a=trial(status,'scan.frost','frost','beam.frost',False,status=status)
        a[0]['result']='Timeout'
        put(db,k,a)
        r=read(db,k,pol,**on)
        check('D1.previous.'+status,None,r['recommended'],r['reason'])
        if status=='failed':
            blocked('D1.unconfirmed_retry',lambda:read(db,k,pol,**on,retry_failed=['try.failed']))
            db,k,pol=direct(wd('restored'))
            put(db,k,trial('failed','scan.frost','frost','runlog',False,status='failed'))
            check('D1.retry','scan.frost',read(db,k,pol,**on,retry_failed=['try.failed'])['recommended'])
            check('D1.retry_budget',None,read(db,k,pol,**on,retry_failed=['try.failed'],max_cost=0)['recommended'])
    p=wd('profile_change')
    db,k,pol=direct(p)
    snap=read(db,k,pol,**on)['snapshot']
    w=json.loads((p/'watch.json').read_bytes());w['sources'].pop()
    save(p/'watch.json',w)
    try:r=read(store(p,read=True),k,pol,**on)
    except (ValueError,cn.ConflictError) as e: check('D1.profile',True,True,str(e))
    else:check('D1.profile',None,r['recommended'],r['reason'])
    blocked('D1.profile.old_snapshot',lambda:read(store(p,read=True),k,pol,**on,snapshot=snap))

def execute(p,k,rev):
    db=store(p,'runner',True)
    db.claim_task(k,expected_revision=int(rev))
    actual=(p/'frost').read_bytes()
    if actual not in (b'0',b'1'):raise ValueError('bad reading')
    r=put(db,k,trial('measured','scan.frost','frost','beam.frost',actual==b'1',raw=actual),release=True)
    return dict(observed=actual.decode(),revision=r['revision'],evidence='reading.measured',attempt='try.measured')
def delivery_test():
    for stale in (False,True):
        p=wd('delivery_'+str(stale))
        db,k,pol=direct(p)
        def finish(actor,rev,**kw):
            return store(p,actor,True).finish_task(k,'Measured',expected_revision=rev,conclusions=['frost'],**(TARGET|kw))
        before=db.audit()
        blocked('D2.preflight',lambda:finish('optic',5))
        check('D2.preflight_no_write',before,db.audit())
        a=read(db,k,pol,direct_confirmation=True)
        if a['recommended']!='scan.frost':raise ValueError(a['reason'])
        released=put(db,k,[],release=True)
        step=sub(PY,'measure',p,k,released['revision'])
        check('D2.external_observation','1',step['observed'],step)
        rev=db.claim_task(k,expected_revision=step['revision'])['revision']
        r=read(db,k,pol,direct_confirmation=True)
        check('D1.confirmed',[None,'already_confirmed',False],[r['recommended'],r['reason'],r['verified']])
        check('D2.measured',True,bool(db.select(k,['frost'],**TARGET)['included']))
        prior=db.audit()
        if stale:
            (p/'frost').write_bytes(b'0')
            blocked('D2.source_replaced',lambda:finish('optic',rev))
            check('D2.no_commit_stale',prior,db.audit())
            check('D2.stale_state','active',db.get_task(k)['status'])
        else:
            for name,actor,revision,opt in [('lease','other',rev,{}),('rev','optic',rev-1,{}),('version','optic',rev,dict(version='r18')),('conditions','optic',rev,dict(conditions='clear'))]:
                blocked('D2.'+name,lambda:finish(actor,revision,**opt))
                check('D2.no_write.'+name,prior,db.audit())
            finish('optic',rev)
            reopened=store(p,read=True);task=reopened.get_task(k)
            check('D2.committed',['done','verified',['frost'],prior['events']+1],[task['status'],task.get('completion'),task['conclusions'],reopened.audit()['events']],task['revision'])

def matched(db,query,**kw):
    opts=TARGET|dict(query=query)|kw
    out=db.next_step(**opts)
    check('FX.indexed.'+query,True,out==db.next_step(full_scan=True,**opts),dict(options=opts,result=out))
    return out
def address(db,title,v='r17',cond='fog',source='lib/phase.ts',more=None):
    k=create(db,title,v)
    put(db,k,[claim('phase'),ev('one','phase',source,cond=cond)]+(more or []))
    return k
def f1():
    p=wd('addr');db=store(p)
    k=address(db,'BeaconFrame.load_window: частота вспышек',v='r16',source='lib/BeaconFrame.ts')
    address(db,'BeaconFrame.flushWindow и SpareFrame.loadWindow',source='lib/SpareFrame.ts')
    before=db.audit()
    for q in ['BeaconFrame.loadWindow','BeaconFrame.load_window','lib/BeaconFrame.ts']:
        r=matched(db,q)
        check('F1.'+q,[k,0,[],True],[(r['task'] or {}).get('task_id'),r['other_matches'],r['decisions'],any('version_different' in w['reasons'] and w['action']=='recheck' for w in r['warnings'])])
    for q in ['SpareFrame.flushWindow','Window.loadBeaconFrame','BeaconFrame.windowLoad']:
        r=matched(db,q)
        check('F1.missing.'+q,['insufficient',None,[]],[r['match_status'],r['task'],r['decisions']])
    for q in ['частота вспышек','loadWindow']:
        check('F1.free.'+q,'matched',matched(db,q)['match_status'])
    for q in ['BeaconFrame.load_window','BeaconFrame.loadWindow','SpareFrame.flushWindow','BeaconFrame.windowLoad']:
        for strict in (False,True):
            for semantic in (False,True):
                opt=TARGET|dict(query=q,require_match=strict,semantic=semantic)
                r=db.context(**opt)
                check('FX.context.'+q,True,r==db.context(**opt,full_scan=True),opt)
                ids=[item['task_id'] for item in r['matches']]
                if strict:check('F1.require.'+q,[k] if q=='BeaconFrame.load_window' or q=='BeaconFrame.loadWindow' and semantic else [],ids,opt)
                elif q=='BeaconFrame.load_window':check('F1.context.found',True,k in ids,opt)
    with Stdio(p) as server:
        for q in ['BeaconFrame.loadWindow','SpareFrame.flushWindow']:
            parity('F1.'+q,p,db,None,TARGET|dict(query=q),server)
    check('FX.reads',before,db.audit())
    r=matched(db,'BeaconFrame.loadWindow')
    db.rebuild_index()
    check('FX.rebuild',r,matched(db,'BeaconFrame.loadWindow'))
    # Граница страницы и смена снимка при попытке её дочитать.
    key=address(db,'Packet summary',source='lib/bundle.ts')
    put(db,key,[item for i in range(10) for item in [claim(f'line{i}'),ev(f'sample{i}',f'line{i}',f'lib/line{i}.ts')]])
    r=matched(db,'lib/bundle.ts',max_bytes=1400)
    check('FX.budget',[True,True],[len(dump(r).encode())<=1400,bool(r.get('next_page') or r.get('resume'))])
    cursor=r.get('next_page') or r.get('resume')
    put(db,key,[claim('extension')])
    blocked('FX.old_cursor',lambda:db.next_step(query='lib/bundle.ts',max_bytes=2048,cursor=cursor,**TARGET))

def f2():
    for index,order in enumerate([('fog','clear'),('clear','fog')]):
        p=wd('env'+str(index));db=store(p)
        keys={cond:address(db,'PhaseGlass.readPhase',cond=cond) for cond in order}
        before=db.audit()
        for q in ['lib/phase.ts','PhaseGlass.readPhase']:
            for cond in order:
                r=matched(db,q,conditions=cond)
                check('F2.'+q+'.'+cond,[keys[cond],1,['use']],[r['task']['task_id'],r['other_matches'],[x['action'] for x in r['decisions']]])
        if index==0:
            with Stdio(p) as server: parity('F2',p,db,None,TARGET|dict(query='lib/phase.ts'),server)
        check('F2.reads',before,db.audit())
    p=wd('adjacent');db=store(p)
    k=address(db,'Primary')
    address(db,'Beside',cond='clear',more=[claim('another'),ev('across','another','lib/bay.ts')])
    check('F2.adjacent',k,matched(db,'lib/phase.ts')['task']['task_id'])
    p=wd('split');db=store(p)
    address(db,'Split',v='r18',more=[ev('cross','phase','lib/phase.ts',cond='clear',project_version='r17')])
    r=matched(db,'lib/phase.ts')
    check('F2.split',[[],True],[r['decisions'],bool(r['warnings'])])
    db=store(wd('separators'))
    k=address(db,'Wrong climate',cond='clear')
    address(db,'Right climate',source='lib\\phase.ts')
    r=matched(db,'lib/phase.ts')
    check('F2.exact_path',[k,[]],[r['task']['task_id'],r['decisions']])

def f3():
    p=wd('basis');(p/'live').write_bytes(b'A')
    write_watch(p,{'lib/pulse.ts':'live'})
    db=store(p);k=create(db,'Pulse')
    put(db,k,[claim('primary'),ev('live','primary','lib/pulse.ts',raw=b'A'),claim('mirror',requires=['primary']),
              ev('middle','mirror','lib/sector.ts'),claim('decision',requires=['mirror']),ev('tip','decision','lib/end.ts')])
    put(db,k,[ev('dark','primary','lib/dark.ts'),claim('independent'),ev('elsewhere','independent','lib/other.ts')])
    put(db,k,[dict(kind='withdraw',target='dark',reason='Wrong calibration')])
    before=db.audit()
    r=matched(db,'lib/dark.ts')
    check('F3.withdrawn_path',[],r['decisions'],r['match_status'])
    (p/'live').write_bytes(b'B')
    r=matched(db,'lib/pulse.ts')
    w=next((x for x in r['warnings'] if x['claim']=='decision'),{})
    terminal=next((x for x in r['warnings'] if x['claim']=='primary'),{})
    basis={'id':'live','source':'lib/pulse.ts','revision':3}
    check('F3.terminal',['recheck',True,basis],[terminal.get('action'),'stale' in terminal.get('reasons',[]),terminal.get('basis')])
    check('F3.basis',['recheck',True,['decision','mirror','primary'],basis],
          [w.get('action'),'prerequisite' in w.get('reasons',[]),w.get('path'),w.get('basis')],r['warnings'])
    check('F3.no_text',False,'Synthetic register dark' in dump(r))
    with Stdio(p) as server:parity('F3',p,db,None,TARGET|dict(query='lib/pulse.ts'),server)
    check('F3.reads',before,db.audit())

def contract(p,schema,version='3.1.0'):
    shape={'type':'object','required':['flashes'],'properties':{'flashes':schema}}
    route={'get':{'responses':{'200':{'description':'Counter','content':{'application/json':{'schema':shape}}}}}}
    save(p/'openapi.json',{'openapi':version,'info':{'title':'Lamp','version':'1'},'paths':{'/lamp':route}})
def openapi_watch(p):
    rows=[dict(kind='openapi',path='openapi.json',source='spec:'+a,conditions='fog',
               operation='GET /lamp 200 application/json',property=['flashes'],assertion=a)
          for a in ('required','nullable','integer','boolean','number','nonnullable','nonnegative_integer')]
    save(p/'watch.json',dict(workspace='lab',sources=rows))
def module_tree(p,n):
    contract(p,dict(type='integer',minimum=0))
    def write(i,s): (p/f'm{i}.ts').write_text(s,encoding='utf-8')
    write(n-1,'export function signal(rec){return rec.flashes;}')
    for i in range(n-2,-1,-1):
        write(i,f"import {{signal as go}} from './m{i+1}.ts'; export function signal(rec){{return go(rec);}}")
    write(n,f"import {{signal as go}} from './m{n-1}.ts'; export function beam(rec){{return go(rec);}}")
    return [dict(id='lamp',module='m0.ts',export='signal',argument=0,input='GET /lamp 200 application/json'),
            dict(id='parallel',module=f'm{n}.ts',export='beam',argument=0,input='GET /lamp 200 application/json')]

def f4():
    p=wd('openapi');openapi_watch(p)
    db=store(p)
    mix=dict(type=['integer','null'],exclusiveMinimum=-4,exclusiveMaximum=-3)
    null=['nullable','required']
    spec=[
        ('nullable',mix,null,'3.1.0'),
        ('enum',mix|dict(enum=[None,-4,-3]),null,'3.1.0'),
        ('integer',mix|dict(type='integer'),[],'3.1.0'),
        ('bool',dict(type=['integer','boolean'],minimum=8,maximum=-2),['boolean','nonnullable','required'],'3.1.0'),
        ('real',mix|dict(type='number'),['nonnullable','number','required'],'3.1.0'),
        ('missingnull',mix|dict(enum=[-4,-3]),[],'3.1.0'),
        ('nullable30',dict(type='integer',minimum=-4,maximum=-3,exclusiveMinimum=True,exclusiveMaximum=True,nullable=True),null,'3.0.3'),
        ('badsyntax',mix|dict(exclusiveMaximum=True),[],'3.1.0')]
    before=db.audit(); fingerprints={}
    for name,schema,expected,v in spec:
        contract(p,schema,v)
        rows=db.scan()['signals']
        measured=sorted(r['assertion'] for r in rows if r['state']=='measured' and r['reason']=='verified')
        check('F4.'+name,expected,measured,dict(input=schema,v=v,states=[[r['assertion'],r['state'],r['reason']] for r in rows]))
        if name in ('integer','missingnull'):
            check('F4.empty_domain.'+name,['empty_domain'],sorted({r['reason'] for r in rows}))
        if name in ('nullable','enum'):fingerprints[name]={r['assertion']:r['observed']['sha256'] for r in rows if r['state']=='measured'}
    check('F4.sha_equivalent',fingerprints['nullable'],fingerprints['enum'])
    check('F4.readonly',before,db.audit())

def inventory(p):
    return {f.name:sha(f) for f in p.iterdir() if f.is_file()}
def f5():
    from continuum_next.contracts import preview,accept
    for n in (15,16,17,18):
        p=wd('graph'+str(n));targets=module_tree(p,n)
        t=save(p/'targets.json',targets)
        initial=inventory(p)
        plan=preview(p,targets,**TARGET)
        args=cli(p)+['--actor','reviewer','contracts',p,'--targets',t,'--version','r17','--conditions','fog']
        out=json.loads(command(args))
        check(f'F5.ready.{n}',[n<=16,n<=16,True,True],[plan['ready'],out['ready'],plan['digest']==out['digest'],initial==inventory(p)])
        def register():return accept(p,targets,db_path=p/'task.db',digest=plan['digest'],**TARGET)
        if n<=16:
            result=register()
            db=store(p);before=db.audit()
            check(f'F5.idempotent.{n}',[True,2,True],[result==register(),before['tasks'],before==db.audit()])
            (p/'m0.ts').write_text('export function signal(rec){return rec.changed;}',encoding='utf-8')
            current=inventory(p)
            blocked(f'F5.stale_digest.{n}',register)
            check(f'F5.preserve_after_stale.{n}',True,current==inventory(p))
        else:
            issue=dict(reason='module_limit_exceeded',group='lamp',modules=n,limit=16)
            check(f'F5.issue.{n}',[issue,issue],[plan['groups']['lamp']['issue'],out['groups']['lamp']['issue']])
            blocked(f'F5.reject_new.{n}',register)
            check(f'F5.no_write_new.{n}',True,initial==inventory(p))
            rejected=command(args+['--confirm',plan['digest']],expect=3)
            check(f'F5.no_write_cli.{n}',True,initial==inventory(p),rejected[:200])
            good=preview(p,targets[1:],**TARGET)
            accept(p,targets[1:],db_path=p/'task.db',digest=good['digest'],**TARGET)
            db=store(p)
            before=db.audit();current=inventory(p)
            blocked(f'F5.reject_populated.{n}',register)
            check(f'F5.no_write_populated.{n}',[True,True],[current==inventory(p),before==db.audit()])

def identity():
    import base64,importlib.util
    dist=md.distribution('continuum-next')
    files={f.as_posix():base64.urlsafe_b64decode(f.hash.value+'==').hex() for f in dist.files
           if f.hash and f.as_posix().startswith('continuum_next/') and f.suffix=='.py'}
    return dict(imported=cn.__version__,installed=dist.version,location=cn.__file__,python=sys.version,files=files,
                extras={m:bool(importlib.util.find_spec(m)) for m in ['mcp','tree_sitter','tree_sitter_typescript']},
                experiments=bool(importlib.util.find_spec('experiments')))
def wheels():
    manifest=json.loads((LAB/'candidate270.snapshot.json').read_bytes())
    files=manifest['files']
    check('W.inputs',[PLAN,SNAP,SNAP,3444,WHEEL],[sha(HERE/'plan.json'),manifest['sha256'],
          sha(json.dumps(files,sort_keys=True).encode()),len(files),sha(LAB/'run-candidate270/continuum_next-2.7.0-py3-none-any.whl')])
    expected={f:v for f,v in files.items() if f.startswith('continuum_next/') and f.endswith('.py')}
    for py,v in ((BASE,'2.6.0'),(FIX,'2.6.1'),(PY,'2.7.0'),(BARE,'2.7.0')):
        info=sub(py,'identity')
        records=info.pop('files')
        check('W.env.'+py.parents[1].name,[v,v,True,False],[info['imported'],info['installed'],Path(info['location']).is_relative_to(py.parents[1]),info['experiments']],info)
        if v=='2.7.0':
            check('W.record.'+py.parents[1].name,[len(expected),True],[len(records),expected==records],sorted(set(records)^set(expected)))
            check('W.extras.'+py.parents[1].name,[py!=BARE]*3,list(info['extras'].values()))
    text=command([PY,*FLAGS,'-m','continuum_next','--help'])
    check('W.cli',True,all(s in text for s in ('recommend','next-step','contracts','serve')))

def old_read(p,k):
    db=store(p,read=True)
    return dict(audit=db.audit(),handoff=db.handoff(k),select=db.select(k,['frost'],**TARGET),
                results=[cn.planning.recommend(db.handoff(k),**TARGET,**opts) for opts in old_options()])
def old_options():
    return [{},dict(objective='score'),dict(objective='one_probe'),dict(compare_history=True),
            dict(retry_failed=['try.old']),dict(compare_history=True,objective='one_probe',retry_failed=['try.old'])]
def legacy_setup(p):
    db=store(p)
    k=create(db)
    put(db,k,[claim(h) for h in H]+[exp('zulu'),exp('alfa','drift')])
    put(db,k,trial('first','alfa','drift','old.sensor',False)+trial('old','zulu','frost','runlog',True,status='failed'))
    return k
def compatibility():
    for py,v in ((BASE,'260'),(FIX,'261')):
        p=wd('origin'+v)
        k=sub(py,'seed',p)
        use=wd('copy'+v)
        shutil.copyfile(p/'task.db',use/'task.db')
        before=sub(py,'legacy',use,k)
        before_hash=sha(use/'task.db')
        current=old_read(use,k)
        check('C.legacy.'+v,True,before==current,dict(old=sha(dump(before).encode()),current=sha(dump(current).encode()),keys=[name for name in current if before[name]!=current[name]]))
        db=store(use,read=True)
        for i,opts in enumerate(old_options()):
            a=db.recommend(k,**TARGET,**opts,direct_confirmation=False,policy=None,offset=0)
            check(f'C.disabled.{v}.{i}',True,before['results'][i]==a,dict(options=opts,choice=a['recommended']))
        a=read(db,k,compare_history=True,retry_failed=['try.old'])
        check('C.new_read.'+v,False,a['verified'],a['reason'])
        b=sub(BARE,'legacy',use,k)
        check('C.bare.'+v,True,b==before)
        again=sub(py,'legacy',use,k)
        check('C.rollback.'+v,[True,True],[before==again,before_hash==sha(use/'task.db')],before['audit'])
        separate=wd('rollback'+v)
        shutil.copyfile(use/'task.db',separate/'task.db')
        final=sub(py,'resume',separate,k)
        check('C.continue.'+v,before['audit']['events']+1,final['events'])
        check('C.unmodified_copy.'+v,before['audit'],db.audit())

def supplemental():
    db,k,o,pol,s=history(wd('offline'),[('alfa',True)])
    put(db,o,sum(s,[]))
    q,old=db.handoff(k),db.handoff(o)
    def predict(packets):
        return cn.planning.recommend(q,history=packets,objective='note_rank',policy=pol,**TARGET)
    check('N2.complete_offline',read(db,k,pol)['recommended'],predict([old])['recommended'])
    blocked('N2.missing_task',lambda:predict([]))
    blocked('N2.duplicate_task',lambda:predict([old,old]))
    blocked('N2.missing_attempts',lambda:predict([{key:v for key,v in old.items() if key!='attempts'}]))
    blocked('N2.dangling_evidence',lambda:predict([old|dict(evidence=[])]))
    put(db,k,[exp('alias',time=1,cost=0,risk=0)]+trial('timeout','alfa','frost','runlog',True,status='failed'))
    pol['bindings'].append(mapping(k,'alias','alfa'))
    r=read(db,k,pol)
    check('N3.alias_repeat',['zulu',['alfa','alias']],[r['recommended'],sorted(row['id'] for row in r['skipped'] if 'already_attempted' in row['reasons'])])
    db,k,pol=direct(wd('incorrect_hit'))
    pol['bindings'][1].update(hit=['dim'],miss=['bright'])
    try:r=read(db,k,pol,direct_confirmation=True)
    except ValueError as e:check('D1.miss_map',True,bool(str(e)),str(e))
    else:check('D1.miss_map',None,r['recommended'],r['reason'])
    db=store(wd('revocation'))
    address(db,'Authentic')
    newer=address(db,'Withdrawn')
    put(db,newer,[dict(kind='withdraw',target='one',reason='Wrong calibration')])
    r=matched(db,'lib/phase.ts')
    check('F2.newer_revocation',[newer,[],True],[r['task']['task_id'],r['decisions'],bool(r['warnings'])])
    db=store(wd('separate_basis'))
    address(db,'Single',cond='clear',more=[ev('alternate','phase','lib/other.ts')])
    r=matched(db,'lib/phase.ts')
    check('F2.wrong_source',[[],True],[r['decisions'],any('conditions_different' in w['reasons'] for w in r['warnings'])])

# MAIN
def main():
    if len(sys.argv)>1 and sys.argv[1]!='run':
        op=sys.argv[1]
        if op=='identity':print(dump(identity()));return
        p=Path(sys.argv[2]).resolve()
        if not p.is_relative_to(HERE):raise ValueError('external path')
        isolated()
        if op=='seed':answer=legacy_setup(p)
        elif op=='legacy':answer=old_read(p,sys.argv[3])
        elif op=='resume':
            db=store(p,'optic',True);put(db,sys.argv[3],[claim('after')]);answer=db.audit()
        elif op=='measure':answer=execute(p,*sys.argv[3:])
        else:raise ValueError(op)
        print(dump(answer));return
    if Path.cwd().resolve()!=HERE:raise ValueError('run in D1 directory')
    from contextlib import chdir
    dest=HERE/((sys.argv[2] if len(sys.argv)>2 else 'evidence')+'.json')
    if dest.exists() or dest.parent.resolve()!=HERE:raise ValueError(dest)
    suites=[wheels,compatibility,rank_test,exclude_test,limits_test,direct_test,negative_test,delivery_test,f1,f2,f3,f4,f5,supplemental]
    if len(sys.argv)>3:suites=[s for s in suites if s.__name__ in sys.argv[3:]]
    if not suites:raise ValueError('empty selection')
    with tempfile.TemporaryDirectory(dir=HERE,prefix='synthetic-') as name, chdir(name):
        isolated()
        for suite in suites:
            print(suite.__name__,flush=True)
            try:suite()
            except Exception:
                err=traceback.format_exc()
                check('harness.'+suite.__name__,'completed','error',err)
            summary=dict(plan=sha(HERE/'plan.json'),driver=sha(HERE/'acceptance.py'),wheel=WHEEL,snapshot=SNAP,
                         argv=[sys.executable,*FLAGS,*sys.argv],suites=[s.__name__ for s in suites],trace=TRACE,checks=CHECKS)
            save(dest,summary)
    bad=[x['case'] for x in CHECKS if not x['ok']]
    print(dump(dict(total=len(CHECKS),failed=bad,output=dest,sha256=sha(dest))))
    sys.exit(1 if bad else 0)

if __name__=='__main__':main()
