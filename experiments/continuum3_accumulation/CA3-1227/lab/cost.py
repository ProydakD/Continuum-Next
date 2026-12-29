"""Квитанции и теневой тариф. Цена подписки и полная стоимость ими не определяются."""
from common import check, data, rows, sha

MEMORY_PREFIXES=('mempalace_', 'continuum_', 'handoff_')


def read_trace(path):
    events=rows(path)
    last=None
    for event in events:
        check(event['previous']==last, 'trace continuity')
        last=sha(data(event))
    return events


def meter(record,folder):
    response=record['response']
    events=read_trace(folder/'trace.jsonl')
    issue=record['issue']
    check(events[0]['body']==issue and events[-1]['event']=='complete' and
          events[-1]['body']==response['final'],'trace endpoints')
    t=response['timing']
    setup=t['memory_ready']-t['memory_start']
    close=t['memory_closed']-t['memory_close']
    elapsed=t['end']-issue['started_ms']
    check(elapsed>0 and setup>=0 and close>=0,'clock drift')
    counts={'calls':0,'mem_calls':0,'mem_args':0,'mem_out':0,'mem_ms':0,'file_reads':0,'edits':0,
            'visible_runs':0,'extra_runs':0,'tool_errors':0,'visible_ms':0,'checks_failed':0}
    pending={}
    bills=[]
    for event in events:
        body=event['body']
        if event['event']=='request':
            index=body['index']
            check(index==counts['calls']+1,'tool sequence')
            pending[index]=event
            counts['calls']+=1
        if event['event']=='response':
            start=pending.pop(body['index'])
            check(start['body']['name']==body['name'],'tool pairing')
            name=body['name']
            result=body['result']
            if isinstance(result,dict) and 'error' in result: counts['tool_errors']+=1
            if name.startswith(MEMORY_PREFIXES):
                counts['mem_calls']+=1
                counts['mem_args']+=len(data(start['body']['arguments']))
                counts['mem_out']+=len(data(result))
                counts['mem_ms']+=event['ms']-start['ms']
            if name=='read_file': counts['file_reads']+=1
            if name=='edit_file': counts['edits']+=1
            if name=='run_checks' and 'smoke' in result:
                counts['visible_runs']+=1
                counts['extra_runs']+=int('extra' in result)
                counts['checks_failed']+=sum(int(v['rc']!=0 or v['timeout']) for v in result.values())
                counts['visible_ms']+=event['ms']-start['ms']
        if event['event']=='usage': bills.append(body)
    check(not pending and counts['calls']==response['final']['actions'],'incomplete tools')
    u=response['final']['usage']
    if u:
        check(bills[-1]['total']==u,'usage mismatch')
        check(u['totalTokens']==u['inputTokens']+u['outputTokens'],'usage total')
    u=u or {}
    i,c,o=(u.get(k) for k in ('inputTokens','cachedInputTokens','outputTokens'))
    # Микроценты не округлять на каждом запросе: десятые доли микро-USD.
    shadow=None
    if None not in (i,c,o) and not u.get('cacheWriteInputTokens') and all(b['last']['inputTokens']<=272000 for b in bills):
        shadow=80*(i-c)+4*c+400*o
    return dict(ended_ms=t['end'],confirmed=None,input_tokens=i,cached_input=c,output_tokens=o,
                cost_microusd=None,memory_microusd=None,repeat_errors=None,reinvestigations=None,stale=None,
                missing_reason='Subscription, setup and operator not invoiced per job; risk annotations separate; effective thread settings, not backend attestations.'+
                              (' Missing usage.' if not u else ''),
                api_microusd=0,shadow_deci_microusd=shadow,cache_write=u.get('cacheWriteInputTokens'),
                reasoning_subset=u.get('reasoningOutputTokens'),engine_receipts=len(bills),
                setup_ms=setup,close_ms=close,queue_ms=t['thread_start']-issue['started_ms'],
                copy_ms=t['copy_end']-t['copy_start'],model_span_ms=t['model_end']-t['model_start'],
                **counts)
