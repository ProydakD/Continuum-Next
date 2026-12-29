"""Файл назначений по схеме комплекта; ACK настроек отделён от аттестации вычислителя."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import sys
from facts import REQUEST, check, digest, emit, parse, rows, sha, uniq, load


def utc(t):
    return datetime.fromtimestamp(t/1000, tz=timezone.utc).isoformat(timespec='milliseconds')


def requested(role, wave, agent, opened, closed, status, outputs, isolation, ack=None, assignment=None):
    if ack:
        check(ack['model']==REQUEST['model'] and ack['effort']==REQUEST['reasoning_effort']
              and ack['ephemeral'] and ack['isolated'] and not ack['inherited_files'] and
              not ack['initial_turns'] and ack['parent'] is None, 'inconsistent session settings')
    check(datetime.fromisoformat(opened) <= datetime.fromisoformat(closed), 'role time reversed')
    return dict(role=role, wave=wave, assignment=assignment, agent_id=agent, requested_model=REQUEST['model'],
                requested_effort=REQUEST['reasoning_effort'],fork_turns='none',observed_model=None,observed_effort=None,
                configuration_evidence=None if not ack else 'thread/start settings only; ack_sha256='+digest(ack),
                isolation_evidence=isolation,issued_utc=opened,finished_utc=closed,status=status,output_refs=outputs)


def roles(root):
    source = (root/'journal/role-events.jsonl').read_bytes()
    grouped = defaultdict(list)
    prefix = b''
    for line in source.splitlines(keepends=True):
        e = parse(line)
        check(line.endswith(b'\n') and e['parent']==(sha(prefix) if prefix else None), 'role log changed')
        prefix += line
        grouped[e['role']].append(e)
    for name, log in grouped.items():
        check(len(log)==3 and [r['op'] for r in log[:2]]==['queue','start'] and
              log[-1]['op'] in ('finish','failed'), 'role not closed: '+name)
        order, start, end = log
        check(order['requested_model']==REQUEST['model'] and order['requested_effort']==REQUEST['reasoning_effort']
              and order['fork_turns']==REQUEST['fork_turns'] and order['utc']<=start['utc'] and
              order['observed_model'] is None and order['observed_effort'] is None and
              start['value']=='/root/'+name, 'wrong research role')
        yield requested(name,str(order['wave']),start['value'],start['utc'],end['utc'],end['op'],[end['value']],
                        'collaboration.spawn_agent; fork_turns=none requested; shared host; '
                        'organizational separation; journal/role-events.jsonl registration timestamps')


def technical(root):
    for name in ('transport01','wire1'):
        path = 'evidence/transport/'+name+'.jsonl'
        trace = rows(root/path)
        kind, payload, ts = ('type','payload','utc_ms') if name=='transport01' else ('event','body','ms')
        events = {e[kind]:e for e in trace}
        check(events['passed'][payload]['api_usd']==0 and events['complete'][payload]['status']=='completed',
              'technical control incomplete')
        job = events['planned'][payload]
        confirm = events['issued'][payload]
        ack = confirm.get('configuration',confirm.get('confirmation'))
        check({k:job.get('requested',job)[k] for k in REQUEST}==REQUEST, 'configuration')
        yield requested(job['role'],'technical',ack['session'],utc(events['issued'][ts]),utc(events['passed'][ts]),
                        'passed',[path],'fresh ephemeral thread; see settings and single callback in '+path,ack)


def build(root, runs):
    assignments = list(roles(root)) + list(technical(root))
    for run in runs:
        plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
        for receipt in rows(root/'export'/run/'primary.jsonl'):
            rid=receipt['id']
            check(receipt['request']==REQUEST, 'worker configuration')
            row=plan[rid]
            thread=receipt['thread']
            link='export/'+run+'/primary.jsonl#'+rid
            assignments.append(requested('worker', f"4:{run}:{row['wave']:03}",thread['session'],
                utc(receipt['started_ms']),utc(receipt['timing']['end']),receipt['judgment']['status'],[link],
                'ephemeral, isolatedDynamicTools, no initial turns/files/parent; '+link,thread,rid))
    uniq(assignments,'agent_id')
    schema = set(load(root/'kit/templates/agent.template.json'))
    check(all(set(row)==schema for row in assignments),
          'agent schema')
    return sorted(assignments, key=lambda a:(a['issued_utc'],a['agent_id']))


if __name__=='__main__':
    entries=build(Path.cwd(), sys.argv[1:])
    print('agents',len(entries),'workers',sum(bool(a['assignment']) for a in entries),'sha256',sha(emit(entries)))
