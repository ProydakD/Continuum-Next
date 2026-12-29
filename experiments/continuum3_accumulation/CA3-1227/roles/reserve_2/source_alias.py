"""Подтверждение исторического регистра имени по ID и агрегированным диапазонам событий."""
from urllib.parse import urlencode
import json
from common import PRIVATE, get, save, sha, utc
from archive import URL

def resolve():
    d=PRIVATE/'r11'
    d.mkdir(exist_ok=True)
    file=d/'names.json'
    if file.exists():
        names=json.loads(file.read_bytes())['github']
    else:
        query="""SELECT repo_name, count() AS events, min(file_time) AS min_date, max(file_time) AS max_date
FROM github_events
WHERE repo_name IN ('Microsoft/TypeScript','microsoft/TypeScript')
AND event_type='IssuesEvent' AND action='opened'
AND file_time >= toDateTime('2014-01-01 00:00:00','UTC')
AND file_time < toDateTime('2025-01-01 00:00:00','UTC')
GROUP BY repo_name ORDER BY repo_name FORMAT JSONEachRow"""
        body=get(URL+'?'+urlencode({'user':'play','query':query}))
        names={}
        for repo in ('Microsoft/TypeScript','microsoft/TypeScript'):
            r=json.loads(get('https://api.github.com/repos/'+repo))
            names[repo]={k:r[k] for k in ('id','full_name','fork')}
        save(file,dict(utc=utc(),url=URL,sql=query,events=[json.loads(line) for line in body.splitlines()],
                       sha256=sha(body),github=names))
    assert names['Microsoft/TypeScript']==names['microsoft/TypeScript']
    print('r11',names['microsoft/TypeScript']['id'])

if __name__=='__main__':
    resolve()
