"""Отдельный закрытый реестр заголовков на момент открытия, без авторов, комментариев и логов."""
import re
import sys
import time
from urllib.parse import urlencode
from common import PRIVATE, FAMILIES, encode, get, json, lines, save, sha, utc
from archive import repository_condition, URL, HISTORICAL

# Выгружаются только ранее выбранные номера. Текст отчётов, код и вложения не запрашиваются.
TITLE_BAN=r'(?i)@|://|[a-z]:[/]|/home/|/users/|[[:cntrl:]]|security|vulnerab|credential|exploit|password|private.key|crypto|authenticat|authori[sz]|decrypt|encrypt|csrf|[ ]xss|injection.attack|token.leak|api.key|personal.data|confidential|cve-[0-9]|[0-9]{7}|[a-zA-Z0-9_-]{48}|thank(s| you)|reported.by|real.name|my.name|email|address.of|user.name|phone|secret|malware|bypass|attack|login|cookie'
LOCAL_BAN=re.compile(TITLE_BAN.replace('[[:cntrl:]]',r'[\x00-\x1f]'))


def imported_titles(key):
    d=PRIVATE/key
    path=d/'opening_titles.jsonl'
    cards=list(lines(d/'review_pool.jsonl'))
    numbers=sorted({c['evidence']['number'] for c in cards})
    links={c['evidence']['number']:c['evidence']['opened'] for c in cards}
    pool_sha256=sha((d/'review_pool.jsonl').read_bytes())
    if path.is_file() and path.with_suffix('.meta.json').is_file():
        prior=json.loads(path.with_suffix('.meta.json').read_bytes())
        if prior.get('pool_sha256')==pool_sha256 and prior['sha256']==sha(path.read_bytes()):
            return
    records=[]
    queries=[]
    for i in range(0,len(numbers),400):
        batch=numbers[i:i+400]
        repo=HISTORICAL.get(key,FAMILIES[key][0])
        sql=f"""SELECT number, toUnixTimestamp(file_time) AS file_hour, title FROM github_events
         WHERE {repository_condition(key)} AND event_type='IssuesEvent' AND action='opened'
         AND number IN ({','.join(map(str,batch))})
         AND length(title) BETWEEN 8 AND 240 AND NOT match(title,'{TITLE_BAN}')
         AND file_time < toDateTime('2025-01-01 00:00:00','UTC')
         ORDER BY number, file_time FORMAT JSONEachRow"""
        body=get(URL+'?'+urlencode({'user':'play','query':sql}),1_000_000)
        queries.append(dict(utc=utc(),query=sql,response_sha256=sha(body)))
        for line in body.splitlines():
            r=json.loads(line)
            title=r['title']
            h=sha(title.encode('utf-8'))
            if not LOCAL_BAN.search(title) and links[r['number']]['title_sha256']==h and links[r['number']]['file_hour']==r['file_hour']:
                records.append(dict(number=r['number'],opening_title=title,title_sha256=h,source_hour=r['file_hour']))
        time.sleep(2)
    assert len({r['number'] for r in records})==len(records)
    path.write_bytes(b''.join(map(encode,records)))
    save(path.with_suffix('.meta.json'),dict(queries=queries,pool_sha256=pool_sha256,sha256=sha(path.read_bytes()),count=len(records),requested=len(numbers)))
    print(key,len(records),'of',len(numbers),flush=True)


if __name__=='__main__':
    for key in sys.argv[1:]:
        imported_titles(key)
