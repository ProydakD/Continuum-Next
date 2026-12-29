"""Технический прогон без рабочего задания: динамический интерфейс, бюджет, изоляция."""
from pathlib import Path
import tempfile
import sys
import time
import secrets
sys.path.insert(0,'field')
from common import ms,save,digest,check,sha
from worker import trace_writer
from transport import App, CONFIG
from cost import verify_usage
from actions import Copy,TOOLS

class Empty:
    tools=[]

def main(tag):
    root=Path('raw')/tag
    check(tag.isalnum() and not root.exists(),'technical identifier')
    root.mkdir()
    trace=trace_writer(root/'trace.jsonl')
    marker=secrets.token_hex(5)
    files={'lib/state.txt':'stamp = '+marker+'\n'}
    replica=Copy(files,['lib/state.txt'],Empty(),lambda e,t:dict(ok=True,output='local-test'))
    issued=dict(role='field_wire_control',requested=CONFIG,started_ms=ms(),marker=marker)
    trace('planned',issued)
    with tempfile.TemporaryDirectory(dir='work') as d,App(Path(d)/'app') as app:
        template=('Техническая проверка одноразовой среды. Единственное действие read_file для lib/state.txt. '
                  'Ответ только: значение stamp, значение счетчика actions_left из Budget и видимые названия инструментов.')
        ack=app.new(TOOLS,**CONFIG)
        trace('issued',dict(confirmation=ack,template=template,tools=TOOLS))
        out=app.turn(template,replica.dispatch,trace,stop_at=time.monotonic()+120,max_tools=4)
    check(out['status']=='completed' and out['actions']==1 and out['usage'] and marker in out['final']
          and '3' in out['final'] and all(t['name'] in out['final'] for t in TOOLS),'invalid proof')
    trace('passed',dict(end_ms=ms(),api_usd=0))
    print(tag,out['status'],out['actions'],out['usage']['totalTokens'],'tokens',flush=True)

if __name__=='__main__':main(sys.argv[1])
