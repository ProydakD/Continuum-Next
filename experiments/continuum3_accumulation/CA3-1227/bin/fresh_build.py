"""Проверяемая локальная вариация изолированного движка для независимого блока S200."""
import argparse
import difflib
from pathlib import Path
import sys

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB/'analysis'))
from facts import check,filehash,load,sha

SOURCE=LAB/'reg/hist02/engine'
AREA=LAB/'fresh'


def exact(text,source,target):
    check(text.count(source)==1,'wrong prior source: '+source[:50])
    return text.replace(source,target)


def segment(text,start,end,body):
    return exact(text,text[text.index(start):text.index(end,text.index(start))],body)


def ledger(text):
    text=segment(text,'def _validate_plan(', 'def _primary(', '''def _validate_plan(plan, stage):
    from freshset import check_plan
    _check(stage=="dev", "supplemental block only")
    return check_plan(plan)


def _imported(parent_id):
    if not parent_id:
        return None
    from f_core import external
    return external()[parent_id]


''')
    return exact(text,'parent = self.records.get(p["parent"])','parent = _imported(p["parent"])')


def worker(text):
    text=exact(text,"checkout=root/'checkout'","checkout=LAB/'raw'/'hist02'/'checkout'")
    return exact(text,"arm=row['arm']","arm='D' if row['arm']=='U' else row['arm']")


def dispatcher(text):
    text=exact(text,'import actions','''sys.path.insert(0,str(Path(__file__).resolve().parent))
import f_core
import actions''')
    text=exact(text,'from ledger import Ledger','from f_ledger import Ledger')
    text=exact(text,'from plan import LAB, provider, read_card, reopen','from f_core import LAB, provider, read_card, reopen')
    text=exact(text,'from worker import owner_state','from f_worker import owner_state')
    text=segment(text,"    directory=root/'checkout'","    def public(edits,extra):",'''    directory=LAB/'raw/hist02/checkout'
    check(directory.resolve()==directory and inventory(directory)==meta['visible'],'unchanged S200 required')
''')
    text=exact(text,"windows and all(w['usedPercent']<92 for w in windows)",
               "windows and all(w['usedPercent']<=60 for w in windows)")
    text=exact(text,"        capacity()","        capacity()\n        f_core.allow(root)")
    text=exact(text,"logical=EMPTY if parent is None else log.snapshot(log.record(parent)['after'])",
               "logical=f_core.origin(parent,initial)")
    text=text.replace("inventory(root/'checkout')","inventory(LAB/'raw/hist02/checkout')")
    text=exact(text,"    design,plan=reopen(opt.run)",'''    check(not opt.execute or opt.stop_before and 0<opt.stop_before<=1798510018,'protected reserve')
    design,plan=reopen(opt.run)''')
    text=exact(text,"int(time.time())+425>=opt.stop_before","int(time.time())+21600>=opt.stop_before")
    text=exact(text,"leave last 425 s for wave completion","six-hour minimum before the delivery reserve")
    return text


def collect(text):
    text=exact(text,"sys.path.insert(0,str(ROOT/'lab'))",'''sys.path.insert(0,str(Path(__file__).resolve().parent))
from f_core import external,reopen''')
    text=exact(text,"'D':('continuum_',)","'U':('continuum_',),'D':('continuum_',)")
    text=exact(text,"previous=log.primary(p['parent'])","previous=external()[p['parent']]")
    text=segment(text,"    check((ROOT/'lab/ledger.py')","    anchors=sorted",'''    reopen(run)
    from f_ledger import Ledger
''')
    return text


def outputs():
    locked=load(LAB/'journal/freeze-hist02.json')['files']
    patch=[]
    for name,change in (('ledger',ledger),('worker',worker),('dispatch',dispatcher),('collect',collect)):
        source=(SOURCE if name!='collect' else LAB/'analysis')/(name+'.py')
        prior=source.read_text('utf8')
        if name!='collect':check(locked['engine/'+source.name]==filehash(source),'original engine drift')
        current=change(prior)
        k='f_'+source.name
        compile(current,k,'exec')
        patch.extend(difflib.unified_diff(prior.splitlines(True),current.splitlines(True),
                     fromfile=source.relative_to(LAB).as_posix(),tofile='fresh/'+k))
        yield k,current.encode()
    yield 'engine.patch.txt',''.join(patch).encode()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--emit',action='store_true')
    args=parser.parse_args()
    check(AREA.resolve()==AREA,'unsafe destination')
    changes=list(outputs())
    if args.emit:
        AREA.mkdir(exist_ok=True)
        for k,b in changes:
            with (AREA/k).open('xb') as f:f.write(b)
    for k,b in changes:
        check((AREA/k).read_bytes()==b,'engine delta mismatch '+k)
        print(k,sha(b))


if __name__=='__main__':main()
