from pathlib import Path
import hashlib,sys,datetime as dt,json
name,status,nxt,blockers,*files=sys.argv[1:]
def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
dest=Path("journal")/(name+'.json')
obj={'checkpoint':name,'utc':dt.datetime.now(dt.timezone.utc).isoformat(),'status':status,'next':nxt,
     'blockers':blockers,'billing':'No API authorization delegated. API spend $0; included usage value not separately billed or known.',
     'frozen_files':{p:sha(p) for p in files}}
with dest.open('x',encoding='utf8',newline='\n') as f: json.dump(obj,f,ensure_ascii=False,indent=2); f.write('\n')
print(dest,sha(dest))
