"""Offline Responses request lint for the two T5 reader profiles. Never sends a request."""
from pathlib import Path
import argparse, copy, json
from hashlib import sha256
from collections import Counter
ROOT=Path(__file__).resolve().parent
CONFIG=json.loads((ROOT/'api-profile-sol-v1.json').read_bytes())
MODELS={'primary':'gpt-6.3-astra','replication':'gpt-6.2-sol'}
FIELDS={'model','reasoning','instructions','input','store','truncation','text','tools','tool_choice',
        'parallel_tool_calls','stream','service_tier','include','metadata'}
def require(ok,why):
    if not ok:
        raise ValueError(why)
def profile():
    require(CONFIG==dict(protocol='continuum.transfer/5',
        agents=dict(model=MODELS['primary'],reasoning_effort='xhigh',fork_turns='none'),
        readers=[dict(role=r,model=m,reasoning={'effort':'xhigh'}) for r,m in MODELS.items()],
        transport=dict(endpoint='/v1/responses',store=False,truncation='disabled'),
        dispatch='coordinator_only',stopping_rule='complete_preregistered_assignments',
        on_unavailable='preserve_pending_no_downgrade'), 'review profile drift')
def canonical(body):
    return json.dumps(body,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
def verify(row):
    require(set(row)=={'id','study','role','body','body_sha256'},'unknown wrapper or missing fields')
    require(isinstance(row['id'],str) and row['id'].strip(),'empty assignment ID')
    require(row['study'] in ('III','VI') and row['role'] in MODELS,'unknown study or reader')
    body=row['body']
    require(isinstance(body,dict) and set(body)<=FIELDS,'unknown body field or hidden cap')
    require(row['body_sha256']==sha256(canonical(body)).hexdigest(),'body mismatch')
    require(body.get('model')==MODELS[row['role']] and body.get('reasoning')=={'effort':'xhigh'},'model or effort')
    require(body.get('store') is False and body.get('truncation')=='disabled','storage or truncation')
    require(isinstance(body.get('input'),(str,list)) and body['input'],'missing input')
    require(body.get('service_tier','default')=='default','unexpected pricing tier')
    if row['study']=='III':
        require(not body.get('tools') and body.get('tool_choice','none')=='none','unexpected tools')
    else:
        require(all(tool.get('type')=='function' for tool in body.get('tools',[])),'only local harness functions')
    return row['role']
def audit(rows):
    profile()
    seen=set()
    counts=Counter()
    for i,row in enumerate(rows,1):
        try:
            role=verify(row)
            require(row['id'] not in seen,'duplicate request ID')
            seen.add(row['id'])
            counts[row['study']+'/'+role]+=1
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            raise ValueError(f'line {i}: rejected ({type(exc).__name__})') from None
    require(seen,'empty input')
    return dict(ok=True,records=len(seen),groups=dict(counts))
def self_test():
    sample=[]
    for role,model in MODELS.items():
        for study in ('III','VI'):
            body=dict(model=model,reasoning={'effort':'xhigh'},store=False,truncation='disabled',input='offline example')
            if study=='III':
                schema=dict(type='object',properties={'probe':{'type':'string','enum':['x','y','abstain']}},
                            required=['probe'],additionalProperties=False)
                body['text']=dict(format=dict(type='json_schema',name='example',strict=True,schema=schema))
            else:
                params=dict(type='object',properties={},required=[],additionalProperties=False)
                body['tools']=[dict(type='function',name='example_read',description='Read the offline example.',
                                    parameters=params,strict=True)]
            sample.append(dict(id=role+study,study=study,role=role,body=body,body_sha256=sha256(canonical(body)).hexdigest()))
    out=audit(sample)
    rejected=[]
    for change in ({'model':'gpt-5.4-mini'},{'reasoning':{'effort':'low'}},{'max_output_tokens':4096},
                   {'max_tokens':300},{'max_completion_tokens':51},{'max_tool_calls':1},{'store':True},
                   {'truncation':'auto'},{'previous_response_id':'foreign'},{'conversation':'other'},
                   {'tools':[{'type':'web_search'}]},{'budget_usd':9},{'timeout':120}):
        row=copy.deepcopy(sample[0])
        row['body'].update(change)
        row['body_sha256']=sha256(canonical(row['body'])).hexdigest()
        try: audit([row])
        except ValueError: rejected.append(next(iter(change)))
        else: raise ValueError('bad body passed')
    for test,rows in [('hash',[dict(sample[1],body_sha256='wrong')]),('duplicate',[sample[0]]*2),('empty',[])]:
        try: audit(rows)
        except ValueError: rejected.append(test)
        else: raise ValueError('bad record passed')
    return dict(offline_only=True,valid_examples=out,rejected=rejected,live_calls=0)
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('jsonl',type=Path,nargs='?',help='Local preflight export, one record per request, no headers')
    args=ap.parse_args()
    if args.jsonl:
        with args.jsonl.open(encoding='utf-8-sig') as f:
            output=audit(json.loads(line) for line in f)
    else:
        output=self_test()
    print(json.dumps(output,indent=2))
