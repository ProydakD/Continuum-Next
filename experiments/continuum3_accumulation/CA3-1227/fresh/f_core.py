"""Пользовательские хранилища и исходный журнал никогда не открываются на запись."""
from functools import lru_cache
from pathlib import Path
import shutil
import sys
import time

LAB=Path.cwd().resolve()
ENGINE=Path(__file__).resolve().parent
BASE=LAB/'reg/hist02/engine'
sys.path[:0]=[str(ENGINE),str(BASE),str(LAB/'analysis')]
import actions
import plan
import freshset
from common import EMPTY,check,data,digest,emit,filehash,inventory,load,physical,rows,save,sha

RUN=freshset.NAME
ROOT=LAB/'raw'/RUN
REG=LAB/'reg'/RUN
LOCK=LAB/'private'/('locked-'+RUN)
SOURCE=LAB/'raw/hist02'
ROLES=LAB/'roles/fresh_p02'


@lru_cache(maxsize=1)
def examiner():
    from integrity import sums
    sums(ROLES)
    sys.path.insert(0,str(ROLES))
    import fresh
    check(Path(fresh.__file__).resolve()==ROLES/'fresh.py','wrong examiner')
    check('probes' not in plan.MODS or plan.MODS['probes'] is fresh,'foreign provider')
    plan.MODS['probes']=fresh
    return fresh


def provider(entry):
    check(entry['step']==200 and 1<=entry['slot']<=8,'additional sample only')
    return examiner()


def reopen(run):
    check(run==RUN and ENGINE==REG/'engine' and ENGINE.resolve()==ENGINE,'original frozen fresh02 only')
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode and __debug__,'-IB -X utf8')
    freeze=load(LAB/'journal/freeze-fresh02.json')
    check(inventory(REG)==freeze['files'],'supplemental engine drift')
    check(inventory(BASE)=={k[7:]:v for k,v in load(LAB/'journal/freeze-hist02.json')['files'].items()
                           if k.startswith('engine/')},'original engine drift')
    design,order,_=freshset.registration(LAB)
    check(inventory(LOCK)==load(REG/'protocol.json')['local'],'local registration')
    return design,order


def read_card(step,slot):
    check(step==200 and 1<=slot<=8,'only S200')
    entry=rows(LOCK/'entries.jsonl')[slot-1]
    frozen=rows(LOCK/'metadata.jsonl')[slot-1]
    provider(entry)
    meta,blobs,report=plan.metadata(entry)
    check(meta==frozen and entry['slot']==slot and entry['step']==step,'new card drift')
    return meta,blobs,report,entry


@lru_cache(maxsize=1)
def external():
    sealed=load(LAB/'journal/fresh-parents.json')
    check(sealed==freshset.sources(LAB),'terminal snapshot receipt')
    return sealed['artifacts']


def origin(parent,initial):
    if not parent:
        check(initial==EMPTY,'nonempty control')
        return EMPTY
    prior=external()[parent]
    source=SOURCE/'packets'/parent[:20]
    check(source==source.resolve(),'unsafe parent path')
    logical=(source/'logical.manifest').read_bytes()
    check(prior['after']==sha(logical) and prior['physical_after']==sha(initial)
          and (source/'physical.manifest').read_bytes()==initial,'wrong logical or physical branch')
    return logical


def allow(root):
    check(root==ROOT and root.resolve()==root and time.time()+21600<1798510018,'resource gate')
    check(shutil.disk_usage(LAB).free>=20*(2**30),'disk reserve')
    check(not (LAB/'journal/fresh02-closed.json').exists(),'already closed')
    gate=load(LAB/'journal/fresh-admit.json')
    for item,h in gate['frozen_files'].items():
        check(filehash(LAB/item)==h,'broken admission')
    check({'journal/fresh-parents.json','journal/hist02-closed.json','journal/freeze-fresh02.json',
           'journal/fresh-design.json','evidence/fresh-preflight.json'}<=gate['frozen_files'].keys(),
          'incomplete admission')
    for parent,d in external().items():
        r=ROOT/'profiles'/parent[:20]
        p=SOURCE/'profiles'/parent[:20]
        check(p.resolve()==p and r.resolve()==r and physical(r)==physical(p),'profile source changed')
        origin(parent,physical(r))
