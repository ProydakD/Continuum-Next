"""Без обращения к моделям. Ни одна роль оценивания не читает чужие оценки."""
from collections import Counter
import argparse
import datetime as dt
from pathlib import Path
import re
import sys
from facts import CHAIN,RISK,check,data,digest,emit,filehash,load,rows,sha,uniq

FIELDS=(*RISK,*('chain.'+k for k in CHAIN))
MULTIPLE={'repeat_errors','reinvestigations','useful_checks','stale','rejected'}
DEFAULT=Path.cwd()
ANON=re.compile(r'[0-9a-f]{20}')


def write(p,b):
    if p.exists():
        check(p.read_bytes()==b,'previous output differs: '+str(p))
        return
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('xb') as f:f.write(b)


def valid_name(s):return bool(re.fullmatch(r'[a-z0-9_]{1,48}',s))


def read_field(row,f):
    return row['chain'][f[6:]] if f.startswith('chain.') else row[f]


def validate_one(row,possible):
    required={'id','evidence','chain','prior_ids',*RISK}
    tag=row.get('id')
    check(required<=row.keys(),str(tag)+' missing '+str(required-row.keys()))
    check(tag in possible and ANON.fullmatch(tag),'outside mask')
    check(type(row['chain']) is dict and set(row['chain'])==set(CHAIN),tag+' wrong chain schema')
    for f in FIELDS:
        value=read_field(row,f)
        check(value is None or type(value)==int and value>=0 and (f in MULTIPLE or value<=1),tag+' '+f)
    prior=row['prior_ids']
    # Только у freshpanel предок находится в отдельном, уже закрытом ряду.
    support=possible[tag].get('context',[]) if type(possible)==dict and type(possible[tag])==dict else []
    check(all(ANON.fullmatch(k) for k in support) and not set(support).intersection(possible),'prior alias scope')
    check(type(prior)==list and tag not in prior and
          all(v in possible or v in support for v in prior) and len(set(prior))==len(prior),tag+' prior_ids')
    check(not row['repeat_errors'] or prior and row['error_opportunity']==1,tag+' unlinked repeated error')
    check(type(row['evidence']) is str and 4<=len(row['evidence'].strip())<=3000,tag+' evidence')
    return {f:row[f] for f in sorted(required)}


def validate(rows_,all_aliases,required):
    index=uniq(rows_)
    check(index.keys()==set(required),f'mismatched selection: need {len(required)}, got {len(index)}')
    return {tag:validate_one(row,all_aliases) for tag,row in index.items()}


def cases(root,suite):
    location=root/'private/masked'/suite
    journal=load(root/'journal'/('mask-'+suite+'.json'))
    manifest=location/'SHA256SUMS'
    check(journal['inventory']==filehash(manifest) and filehash(root/'reg/judging.md')==journal['protocol'],'lock')
    for record in manifest.read_bytes().decode().splitlines():
        h,f=record.split('  ',1)
        p=location/f
        check(p.resolve().is_relative_to(location.resolve()) and filehash(p)==h,'changed masked evidence')
    aliases=uniq(rows(location/'index.jsonl'))
    check(len(aliases)==journal['aliases'],'case count changed')
    return aliases


def read_judge(root,role,aliases,target):
    check(valid_name(role),'unsafe role')
    return validate(rows(root/'roles'/role/'verdicts.jsonl'),aliases,target)


def resolve(one,two,three=None):
    if one==two:
        return one,'joint_unknown' if one is None else 'agree'
    if three is not None and three in (one,two):return three,'third_confirms'
    return None,'disputed'


def differences(a,b):
    check(set(a)==set(b),'different reviewer universes')
    out=[]
    for tag in sorted(a):
        dispute=[k for k in FIELDS if read_field(a[tag],k)!=read_field(b[tag],k)]
        if dispute:out.append(dict(id=tag,fields=dispute))
    return out


def combine(a,b,c,aliases):
    # Строгое согласие двух оценок. Неизвестно — не отрицательное заключение.
    ds=differences(a,b)
    check(set(c)=={v['id'] for v in ds} or not c,'incomplete third opinion')
    rows_out=[]
    metrics={f:Counter() for f in FIELDS}
    for tag in sorted(a):
        merged=dict(id=aliases[tag],alias=tag,chain={},disputed=[],arbitrated=[])
        for f in FIELDS:
            third=read_field(c[tag],f) if tag in c else None
            value,rule=resolve(read_field(a[tag],f),read_field(b[tag],f),third)
            metrics[f][rule]+=1
            if rule=='disputed':merged['disputed'].append(f)
            if rule=='third_confirms':merged['arbitrated'].append(f)
            if f.startswith('chain.'):merged['chain'][f[6:]]=value
            else:merged[f]=value
        if merged['repeat_errors'] and merged['error_opportunity']!=1:
            merged['repeat_errors']=None
            merged['disputed'].append('repeat_opportunity_not_established')
        rows_out.append(merged)
    summary=dict(assignments=len(rows_out),differing_assignments=len(ds),
        differing_cells=sum(len(x['fields']) for x in ds),all_cells=len(a)*len(FIELDS),
        resolved_assignments=sum(bool(x['arbitrated']) and not x['disputed'] for x in rows_out),
        undecided_assignments=sum(bool(x['disputed']) for x in rows_out),third=len(c),
        by_field={f:dict(count) for f,count in metrics.items()})
    return rows_out,summary


def blinded(root,suite,roles):
    check(len(roles)==2 and len(set(roles))==2,'two independent reviewers required')
    idx=cases(root,suite)
    inputs=[read_judge(root,r,idx,idx) for r in roles]
    conflicts=differences(*inputs)
    out=root/'private/disputes'/suite
    write(out/'ids.jsonl',emit(conflicts))
    proof=root/'journal'/('disputes-'+suite+'.json')
    details=dict(suite=suite,roles=roles,show=filehash(out/'ids.jsonl'),rubric=filehash(root/'reg/judging.md'),
                 assessments=[filehash(root/'roles'/r/'verdicts.jsonl') for r in roles],
                 overlap=len(idx),differing=len(conflicts))
    if not proof.exists():write(proof,data(details|{'utc':dt.datetime.now(dt.timezone.utc).isoformat()})+b'\n')
    else:check(all(load(proof)[k]==v for k,v in details.items()),'assessment drift')
    print(suite,len(idx),'of which disputed',len(conflicts),'cells',sum(len(r['fields']) for r in conflicts))


def publish(root,suite,third):
    registration=load(root/'journal'/('disputes-'+suite+'.json'))
    roles=registration['roles']
    blinded(root,suite,roles)
    index=cases(root,suite)
    if third:check(third not in roles and valid_name(third),'separate adjudicator required')
    rawkey=root/'private/mask-key'/(suite+'.json')
    check(filehash(rawkey)==load(root/'journal'/('mask-'+suite+'.json'))['key'],'key commitment')
    key=load(rawkey)
    alias_map={tag:rid for by_run in key.values() for rid,tag in by_run.items()}
    check(set(alias_map)==set(index) and len(set(alias_map.values()))==len(index),'bad aliases')
    a,b=[read_judge(root,r,index,index)for r in roles]
    ds=differences(a,b)
    c=read_judge(root,third,index,[r['id'] for r in ds]) if third else {}
    output,table=combine(a,b,c,alias_map)
    dest=root/'export/review'/suite
    write(dest/'index.jsonl',emit(list(index.values())))
    write(dest/'one.jsonl',emit(list(a.values())))
    write(dest/'two.jsonl',emit(list(b.values())))
    write(dest/'third.jsonl',emit(list(c.values())))
    write(dest/'disputes.jsonl',emit(ds))
    write(dest/'consensus.jsonl',emit(output))
    write(dest/'summary.json',data(table)+b'\n')
    write(dest/'source.json',data(dict(suite=suite,roles=roles,third=third,
          original_hashes=registration['assessments']+([filehash(root/'roles'/third/'verdicts.jsonl')] if c else []),
          runs=sorted(key)))+b'\n')
    print('adjudicated',table['third'],'assignments with residual differences',table['undecided_assignments'])
    return verify(dest)


def verify(dest):
    index=uniq(rows(dest/'index.jsonl'))
    a,b=[validate(rows(dest/(name+'.jsonl')),index,index) for name in ('one','two')]
    ds=differences(a,b)
    check(ds==rows(dest/'disputes.jsonl'),'missing evaluation difference')
    source=load(dest/'source.json')
    panel=source['roles']+([source['third']] if source['third'] else [])
    check(len(panel)==len(set(panel)) and len(source['roles'])==2,'panel identity')
    c=validate(rows(dest/'third.jsonl'),index,[r['id'] for r in ds] if source['third'] else [])
    joined=rows(dest/'consensus.jsonl')
    mapping={r['alias']:r['id'] for r in joined}
    check(set(mapping)==set(index) and len(set(mapping.values()))==len(index),'bad linkage')
    calculated,table=combine(a,b,c,mapping)
    check(calculated==joined and table==load(dest/'summary.json'),'consensus mismatch')
    return uniq(joined)


def main():
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['validate','disputes','join','verify'])
    a.add_argument('suite')
    a.add_argument('roles',nargs='*')
    a.add_argument('--third-subset',action='store_true')
    opt=a.parse_args()
    check(valid_name(opt.suite),'invalid selection')
    if opt.action=='validate':
        role,=opt.roles
        idx=cases(DEFAULT,opt.suite)
        path=DEFAULT/'private/disputes'/opt.suite/'ids.jsonl'
        required=uniq(rows(path)) if opt.third_subset else idx
        print('valid',len(read_judge(DEFAULT,role,idx,required)),'of',len(required))
    if opt.action=='disputes':blinded(DEFAULT,opt.suite,opt.roles)
    if opt.action=='join':
        check(len(opt.roles)<=1,'third role only')
        publish(DEFAULT,opt.suite,opt.roles[0] if opt.roles else None)
    if opt.action=='verify':
        print('panel checked',len(verify(DEFAULT/'export/review'/opt.suite)))


if __name__=='__main__':main()
