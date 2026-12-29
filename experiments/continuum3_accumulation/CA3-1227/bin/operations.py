"""Опорная запись оператора только в временном изолированном профиле, не профиль участника."""
import argparse
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path('lab').resolve()))
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory,physical
from dmemory import Memory

ROOT=Path.cwd()
STATE=ROOT/'work'/'steward'
PROJECT=STATE/'case'
PROFILE=STATE/'private-profile'
CONDITIONS='Только лаборатория CA3-1227, зафиксированные входы. Продукт 2.7.4 без изменений.'
JOB='CA3-1227'


def invoke(client,op,**kw):
    obj=client.call('continuum_task',dict(operation='continuum_'+op,arguments=kw))
    check('task' in obj,'steward operation did not succeed: '+op+' '+str(obj.get('error',''))[:100])
    return obj['task']


def current():
    path=STATE/'state.jsonl'
    return rows(path)[-1]['task'] if path.is_file() else None


def checkpoint(task):
    with (STATE/'state.jsonl').open('ab') as stream:
        stream.write(emit([dict(ms=ms(),task=task)]))
        stream.flush()
    return task


def session(label,source,observation,next_step,finish):
    check(label.isalnum() and source.resolve().is_relative_to(ROOT/'journal') and source.is_file(),'unsupported input')
    check(not (ROOT/'journal'/('operations-'+label+'.json')).exists(),'closed marker')
    check(not STATE.is_symlink() and (not STATE.exists() or STATE.resolve()==STATE),'operations folder')
    contract=ROOT/'reg'/'registration.md'
    if not PROJECT.exists():durable(PROJECT/'registration.md',contract.read_bytes())
    version=filehash(contract)
    check(filehash(PROJECT/'registration.md')==version,'changed operating conditions')
    started=ms()
    evidence=load(source)
    record=source.name+' '+filehash(source)
    with Memory('D',directory=PROJECT,profile=PROFILE,version=version,
          python=ROOT/'work/denv/Scripts/python.exe',weights=STATE/'none',template=STATE/'none') as m:
        project=m.call('continuum_project',{})
        check(project['kind']=='folder' and not project['archive_wings'] and not project['watch'],'wrong operator context')
        recall=m.call('continuum_recall',dict(query=JOB,version=version,conditions=CONDITIONS,require_match=True))
        check('current' in recall,'no context')
        task=current()
        if task is None:
            check(not recall['current']['matches'],'unrelated task')
            task=checkpoint(invoke(m,'create_task',title=JOB,objective='Воспроизводимое исследование с контролем прошлого',
                     next_step=next_step,version=version))
        check(task['status']!='done','already closed')
        task=checkpoint(invoke(m,'claim_task',task_id=task['id'],expected_revision=task['revision']))
        result=observation+' Опора: '+record+'.'
        task=checkpoint(invoke(m,'checkpoint_task',task_id=task['id'],expected_revision=task['revision'],
                  result=result,next_step=next_step,release=not finish))
        if finish:
            task=checkpoint(invoke(m,'finish_task',task_id=task['id'],expected_revision=task['revision'],
                  result=result,conclusions=[]))
    save(ROOT/'journal'/('operations-'+label+'.json'),dict(source=record,mode='temporary operator only',
        stage=task['status'],rev=task['revision'],version=version,start_ms=started,end_ms=ms(),
        binding=digest([project[k]for k in ('project_id','checkout_id','workspace')]),
        profile=sha(physical(PROFILE)),task_sha256=digest(task['id'])))
    print('operator only',task['status'],task['revision'],'ms',ms()-started)


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('label')
    a.add_argument('source',type=Path)
    a.add_argument('observation')
    a.add_argument('next_step')
    a.add_argument('--finish',action='store_true')
    opt=a.parse_args()
    session(opt.label,opt.source,opt.observation,opt.next_step,opt.finish)
