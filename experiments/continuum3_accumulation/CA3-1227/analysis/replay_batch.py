"""Ускоренный офлайн повтор после закрытия. Оригинальный судья и формат каждой квитанции."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
import argparse
import itertools
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,filehash,load,rows,uniq
import offline_repeat


def fill(root,run,threads):
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
    check(root==Path.cwd() and (root/'private').is_dir() and (root/'raw').is_dir(),'local lab only')
    check(threads in (1,2,3) and run in ('hist02','hist05'),'local historical scope')
    path=root/'export'/run
    closed=root/'journal'/f'{run}-closed.json'
    check(closed.is_file() and not (path/'repeat.jsonl').exists(),'closed, not previously repeated only')
    check(load(path/'attestation.json')['prefix_sha256']==filehash(path/'primary.jsonl'),'unsealed observations')
    gate=load(root/'journal'/f'freeze-{run}.json')
    for k,v in gate['files'].items():
        f=root/'reg'/run/k
        check(f.resolve()==f and f.is_relative_to(root/'reg'/run) and filehash(f)==v,'engine drift')
    for name in ('analysis/rejudge.py','analysis/offline_repeat.py'):
        lock=load(root/'journal/repeat-procedure.json')['frozen_files'][name]
        check(filehash(root/name)==lock,'replay procedure drift')
    sys.path.insert(0,str(root/'reg'/run/'engine'))
    from common import durable
    from dispatch import assess
    from plan import reopen,read_card
    config,assignment=reopen(run)
    check(config['mode']=='historical','historical only')
    directory=root/'work'/'replayed'/run
    directory.mkdir(parents=True,exist_ok=True)
    records=uniq(rows(path/'primary.jsonl'))
    seen=set()
    completed=0
    # Один и тот же барьер, до трёх раздельных контейнеров, как в dispatch.judge_and_close.
    with ThreadPoolExecutor(max_workers=threads) as pool:
        for wave,block in itertools.groupby(assignment,key=lambda x:x['wave']):
            chunk=[p for p in block if p['id'] in records]
            if not chunk:continue
            first=chunk[0]
            prepared=read_card(first['step'],first['slot'])
            futures={}
            for a in chunk:
                rid=a['id']
                output=directory/(rid+'.json')
                check(rid not in seen and output.resolve().parent==directory,'duplicate replay identity')
                seen.add(rid)
                if output.is_file():
                    prev=load(output)
                    check(prev['id']==rid and prev['digest']==digest(
                        {k:v for k,v in prev.items() if k!='digest'}),'invalid existing receipt')
                    continue
                future=pool.submit(offline_repeat.row,run,records[rid],a,'historical',assess,prepared)
                futures[future]=output
            for future in as_completed(futures):
                item=future.result()
                target=futures[future]
                check(item['id']==target.stem and not target.exists(),'unexpected competing replay')
                durable(target,data(item)+b'\n')
                completed+=1
            if wave%20==0:print('replayed',len(seen),'new',completed,flush=True)
    check(seen==set(records),'replay coverage')
    # Итоговая сборка и сравнение прежним однопоточным кодом. Рабочие файлы уже проверены.
    offline_repeat.repeat(run)
    summary=offline_repeat.report(root,run)
    print(summary['counts'],'differences',len(summary['differences']),summary['sha256'])


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=['hist02','hist05'])
    a.add_argument('--threads',type=int,choices=[1,2,3],default=3)
    a.add_argument('--execute-local',action='store_true',required=True)
    options=a.parse_args()
    fill(ROOT,options.run,options.threads)
