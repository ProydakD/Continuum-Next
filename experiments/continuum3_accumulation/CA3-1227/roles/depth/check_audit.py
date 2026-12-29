"""Отрицательные тесты только валидатора; не касаются исходной трассы и серверов."""
import copy
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit


def reject(folder,receipt,events,expected):
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        dest=Path(temp)
        stream=b''.join(audit.encode(item)+b'\n' for item in events)
        (dest/'events.jsonl').write_bytes(stream)
        # Пересчитываем внешний хеш, чтобы проверять внутренние связи, а не только файл.
        (dest/'receipt.json').write_bytes(audit.encode(dict(receipt,events=audit.h(stream))))
        try:
            audit.audit(dest)
        except ValueError as exc:
            if str(exc)==expected:
                print('REJECT',expected)
                return
            raise
        raise AssertionError('missing rejection: '+expected)


def main(label):
    audit.verify(re.fullmatch('[a-z][a-z0-9]{0,20}',label),'label')
    folder=audit.HERE/label
    private=audit.HERE.parents[1]/'private/depth'
    pack=audit.load(folder/'receipt.json')
    events=audit.lines(folder/'events.jsonl')
    audit.audit(folder)
    for condition,field,value,message in [
        (lambda e:e['event']=='opening' and e['source'] is not None, 'source',None,'copied parent'),
        (lambda e:e.get('tag')=='store', 'text','0'*64,'written ID or body'),
        (lambda e:e.get('name')=='continuum_recall', 'query','not-a-registered-query','query text'),
        (lambda e:e.get('tag')=='by_id','requested','0'*64,'foreign read'),
    ]:
        altered=copy.deepcopy(events)
        next(e for e in altered if condition(e))[field]=value
        reject(private,pack,altered,message)
    altered=copy.deepcopy(events)
    next(c for e in altered for c in e.get('hits',[]) if c.get('action')=='recheck')['text']='0'*64
    reject(private,pack,altered,'D disclosure')
    altered=copy.deepcopy(events)
    next(c for e in altered for c in e.get('hits',[]) if c.get('via'))['id']='0'*64
    reject(private,pack,altered,'unexpected ID from storage')
    audit.verify(audit.sha(folder/'events.jsonl')==pack['events'],'changed original')
    print('VALIDATOR OK: 6/6')


if __name__=='__main__':
    main(sys.argv[1])
