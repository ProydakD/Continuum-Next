from pathlib import Path
import sys, time, os, json, secrets
sys.path.insert(0,'lab')
from transport import App, CONFIG
tag=sys.argv[1]
folder=Path('raw')/tag
folder.mkdir()
ticket=secrets.token_hex(5)
def record(event,obj):
    row={'utc_ms':time.time_ns()//1000000,'type':event,'payload':obj}
    with (folder/'trace.jsonl').open('a', encoding='utf8',newline='\n') as f:
        f.write(json.dumps(row,ensure_ascii=False)+'\n'); f.flush();os.fsync(f.fileno())
    print(event, str(obj)[:450],flush=True)
record('planned',dict(**CONFIG,role='transport_probe',stage='technical',ticket=ticket))
with App(Path('work')/tag,timeout=120) as a:
    request="Техническая проверка одноразового рабочего места. Вызови только current_file ровно один раз. В ответе укажи значение поля stamp и список доступных тебе имён инструментов. Больше ничего."
    tools=[{'type':'function','name':'current_file','description':'Тестовый файл','inputSchema':{'type':'object','properties':{},'additionalProperties':False}}]
    attestation=a.new(tools,**CONFIG)
    record('issued',{'request':request,'configuration':attestation,'tools':tools})
    end=a.turn(request,lambda n,args:{'stamp':ticket},record,stop_at=time.monotonic()+120,max_tools=2)
    if not (end['status']=='completed' and end['actions']==1 and ticket in end['final'] and end['usage']): raise ValueError('check failed')
    record('passed',{'api_usd':0,'billing':'included; no total monetary cost asserted'})
