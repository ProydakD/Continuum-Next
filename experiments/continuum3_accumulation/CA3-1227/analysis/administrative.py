"""Чтение границ календарного резерва. Не управляет выдачей и не меняет ни одной оценки."""
from collections import Counter
from facts import check,load,sha,filehash
from stats import contrasts

FIRST=1798465200
SECOND=1798467000
MARGIN=425
MINIMUM=222


def possible(when,wave,resource,free):
    return bool(resource and free>10*1024**3 and MINIMUM<=wave<240 and
                FIRST<=when+MARGIN<SECOND)


def slice_at(records):
    main=[x for x in records if x['role']=='main']
    probes=[x for x in records if x['role']=='probe']
    others=[x for x in records if x['role']=='rebuild']
    return dict(sealed=len(records),main=len(main),probes=len(probes),rebuilds=len(others),
                last=max(x['wave'] for x in records),effects=contrasts(main,probes))


def measure(root,observations):
    file=root/'journal/schedule-cut.json'
    receipt=load(file)
    split=receipt['wave']
    initial=[x for x in observations if x['wave']<=split]
    after=[x for x in observations if x['wave']>split]
    check(receipt['plan_sha256']==filehash(root/'reg/hist02/plan.jsonl') and receipt['issues_by_check']==0 and
          receipt['first_stop']==FIRST and receipt['second_stop']==SECOND and
          receipt['run']=='hist02' and receipt['sealed']==len(initial) and
          receipt['anchor']==load(root/'journal'/('hist02-%03d.json'%split)),
          'administrative cut is not an immutable wave')
    check(receipt['allowed']==possible(receipt['at_unix'],split,receipt['resource_ready'],receipt['free_bytes']),
          'continuation rule')
    check(not after or receipt['allowed'],'unexpected extension')
    sealed=root/'export/hist02/sealed.jsonl'
    body=sealed.read_bytes().splitlines(keepends=True)
    check(len(body)==len(observations) and sha(b''.join(body[:len(initial)]))==receipt['files']['sealed.jsonl'],
          'original administrative sample changed')
    check(all(x['started_ms']>=receipt['at_unix']*1000 for x in after),'not prospectively registered')
    return dict(initial=slice_at(initial),observed=slice_at(observations),extra=len(after),
              first_stop=FIRST,second_stop=SECOND,margin=MARGIN,receipt=filehash(file),
              allowed=receipt['allowed'],added_waves=sorted({x['wave'] for x in after}),
              added_roles=Counter(x['role'] for x in after),initial_sha256=receipt['files']['sealed.jsonl'])


def local(root,lab):
    receipt=load(root/'journal/schedule-cut.json')
    directory=lab/'work/initial-stop-hist02'
    for name,value in receipt['files'].items():
        f=directory/name
        check(f.resolve()==f and f.parent==directory and filehash(f)==value,'preserved snapshot drift')
    return len(receipt['files'])
