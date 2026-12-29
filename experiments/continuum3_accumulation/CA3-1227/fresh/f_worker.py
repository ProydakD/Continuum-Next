"""Копия только текущей выдачи; после завершения запрещено создавать второй turn."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

import actions
import controls
import dmemory
from common import EMPTY, check, data, digest, durable, filehash, inventory, load, ms, nbytes, physical, save, sha
from plan import ENGINE, LAB
from transport import App, CONFIG


def profile_path(root, rid):
    return root/'profiles'/rid[:20]


def receipt_dir(root,rid):
    return root/'packets'/rid[:20]


def trace_writer(path):
    previous=None
    def record(event,payload):
        nonlocal previous
        row=dict(ms=ms(),event=event,body=payload,previous=previous)
        line=data(row)
        with path.open('ab') as stream:
            stream.write(line+b'\n')
            stream.flush()
            os.fsync(stream.fileno())
        previous=sha(line)
    return record


def memory(arm,checkdir,profile,version):
    module=dmemory if arm.startswith('D') else controls
    python=LAB/'work'/('denv' if arm.startswith('D') else 'cenv')/'Scripts/python.exe'
    return module.Memory(arm,directory=checkdir,profile=profile,version=version,python=python,
        weights=Path.home()/'.cache/chroma/onnx_models/all-MiniLM-L6-v2',template=ENGINE/'handoff.md')


def owner_state(root,parent):
    return EMPTY if parent is None else physical(profile_path(root,parent))


def run_one(root,row,issue,specification,logical,initial):
    rid=row['id']
    folder=receipt_dir(root,rid)
    folder.mkdir(exist_ok=False,parents=True)
    check(folder.parent.parent==root,'bad job path')
    trace=trace_writer(folder/'trace.jsonl')
    times={'thread_start':ms()}
    trace('issued',issue)
    checkout=LAB/'raw'/'hist02'/'checkout'
    request_text,hints,files,allowed_files,public=specification
    check({key:sha(text.encode()) for key,text in files.items()}==issue['visible'],'changed input')
    previous=row['parent']
    permanent=row['role']!='probe' and row['arm']!='A'
    allowed=issue['started_ms']+actions.WALL*1000
    with tempfile.TemporaryDirectory(dir=LAB/'work',prefix='q') as tmp:
        tmp=Path(tmp)
        profile=profile_path(root,rid) if permanent else tmp/'copy'
        times['copy_start']=ms()
        check(owner_state(root,previous)==initial,'parent state changed')
        if previous is None:
            profile.mkdir(parents=True)
        else:
            shutil.copytree(profile_path(root,previous),profile)
        check(physical(profile)==initial,'copy mismatch')
        times['copy_end']=ms()
        template=(ENGINE/'READER.txt').read_text('utf8')
        arm='D' if row['arm']=='U' else row['arm']
        with App(tmp/'host',timeout=120) as app:
            times['memory_start']=ms()
            with memory(arm,checkout,profile,row['snapshot']) as adapter:
                times['memory_ready']=ms()
                work=actions.Copy(files,allowed_files,adapter,public)
                invitation=actions.reader(template,request_text,row['snapshot'],issue['session'],adapter,hints)
                tools=actions.TOOLS+adapter.tools
                save(folder/'request.json',dict(invitation=invitation,tools=tools,config=CONFIG))
                config=app.new(tools,**CONFIG)
                trace('thread',config)
                times['model_start']=ms()
                stop_at=time.monotonic()+(allowed-ms())/1000
                check(stop_at>time.monotonic()+1,'setup exhausted budget')
                last=app.turn(invitation,work.dispatch,trace,stop_at=stop_at,max_tools=actions.LIMIT)
                times['model_end']=ms()
                durable(folder/'patch.diff',work.patch().encode())
                save(folder/'changes.json',work.edits())
                times['memory_close']=ms()
            times['memory_closed']=ms()
        times['client_closed']=ms()
        scratch=physical(profile)
        # Диспетчер дополнительно сверяет весь каталог до и после барьера.
        check({p:sha(text.encode()) for p,text in work.original.items()}==issue['visible'],'copy mutation')
        check(owner_state(root,previous)==initial,'parent mutation')
        saved=scratch if permanent else initial
        if permanent and work.writes:
            logical=data(([] if logical==EMPTY else json.loads(logical))+[dict(version=row['snapshot'],writes=work.writes)])
    check(owner_state(root,previous)==initial,'parent mutation after cleanup')
    times['end']=ms()
    for name,value in [('physical',saved),('logical',logical),('working',scratch)]:
        durable(folder/(name+'.manifest'),value)
    response=dict(assignment=rid,session=issue['session'],timing=times,working_bytes=nbytes(scratch),
                  profile_bytes=nbytes(saved),writes=work.writes,physical_parent_confirmed=sha(initial),
                  thread_settings=config,final=last,artifacts=inventory(folder))
    save(folder/'response.json',response)
    return rid


def recover(root,row):
    folder=receipt_dir(root,row['id'])
    if not (folder/'response.json').is_file(): return None
    response=load(folder/'response.json')
    check(response['assignment']==row['id'],'response from other assignment')
    check(all(filehash(folder/k)==v for k,v in response['artifacts'].items()),'response changed')
    physical_data=(folder/'physical.manifest').read_bytes()
    source=owner_state(root,row['parent'])
    check(sha(source)==response['physical_parent_confirmed'],'original profile drift')
    actual=owner_state(root,row['id']) if row['role']!='probe' and row['arm']!='A' else source
    check(actual==physical_data,'physical snapshot drift')
    return response,(folder/'logical.manifest').read_bytes(),physical_data
