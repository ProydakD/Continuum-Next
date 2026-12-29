"""Получение только обезличенной проекции GH Archive. Не запрашивать авторов и тексты."""
import re
import sys
import time
from urllib.parse import urlencode
from common import PRIVATE, FAMILIES, save, sha, get, utc, json

URL = 'https://play.clickhouse.com/'
HISTORICAL={}


def repository_condition(key):
    repo=FAMILIES[key][0]
    if key=='r11':
        names=json.loads((PRIVATE/key/'names.json').read_bytes())['github']
        current=json.loads((PRIVATE/key/'git.json').read_bytes())['github']
        assert set(names)=={'Microsoft/TypeScript','microsoft/TypeScript'}
        assert all(m['id']==current['id'] and m['full_name']==current['full_name'] for m in names.values())
        return "repo_name IN ('Microsoft/TypeScript','microsoft/TypeScript')"
    return "repo_name='"+repo+"'"

# Сверяется с запретом в самом фильтре Git. Площадка не возвращает сами тексты.
BAN = r'(?i)security|vulnerab|credential|exploit|passw[o0]rd|private key|cryptogra|authentication|authorization|authorisation|decryption|encryption|csrf|[ ]xss|injection attack|token leak|api.key[=:]|personal data|confidential|cve-[0-9]|[0-9a-z._%+-]+@[0-9a-z.-]+[.][a-z]{2,}'
ISSUE_REF = r'(?i)(?:^|[[:space:](])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|address(?:es|ed)?)[: ]+(?:issue[ ]+)?(?:#|https://github.com/{repo}/issues/)([0-9]{1,8})'


def query(key, kind):
    repo=HISTORICAL.get(key,FAMILIES[key][0])
    assert re.fullmatch('[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+',repo)
    if kind=='issues':
        fields="""length(body) AS bytes, length(title) AS title_bytes,
            lower(hex(SHA256(title))) AS title_sha256, lower(hex(SHA256(body))) AS body_sha256,
            lower(hex(SHA256(lowerUTF8(replaceRegexpAll(title, '[[:punct:][:space:]]+', ' '))))) AS normalized_title_sha256,
            wordShingleMinHashCaseInsensitiveUTF8(title, 2, 4) AS title_minhash,
            wordShingleMinHashCaseInsensitiveUTF8(body, 5, 6) AS body_minhash"""
        where="event_type='IssuesEvent' AND action='opened' AND length(body)>=20 AND length(title)>=8"
    else:
        fields=f"""arrayDistinct(extractAll(concat(title,' ',body), '{ISSUE_REF.replace('{repo}',repo)}')) AS refs,
            merge_commit_sha AS merge_sha, head_sha AS head, toUnixTimestamp(merged_at) AS merged"""
        where="event_type='PullRequestEvent' AND action IN ('opened','closed') AND notEmpty(refs)"
    return f"""SELECT number, toUnixTimestamp(created_at) AS created, toUnixTimestamp(updated_at) AS updated,
        toUnixTimestamp(file_time) AS file_hour, action, {fields}
        FROM github_events
        WHERE {repository_condition(key)} AND {where}
        AND file_time >= toDateTime('2014-01-01 00:00:00','UTC')
        AND file_time < toDateTime('2025-01-01 00:00:00','UTC')
        AND NOT match(concat(title,' ',body), '{BAN}')
        ORDER BY number, created, file_time FORMAT JSONEachRow"""


def download(key, kind):
    suffix='.former' if key in HISTORICAL else ''
    (PRIVATE/key).mkdir(exist_ok=True)
    path=PRIVATE/key/(kind+'.jsonl')
    if path.exists():
        return
    q=query(key,kind)
    stamp=dict(url=URL,anonymous_user='play',sql=q,started=utc())
    if key in HISTORICAL:
        old=json.loads(get('https://api.github.com/repos/'+HISTORICAL[key]))
        current=json.loads((PRIVATE/(key+'.git.json')).read_bytes())['github']
        assert old['id']==current['id'] and old['full_name']==current['full_name']
        stamp.update(github_repository_id=old['id'],canonical=old['full_name'],historical=HISTORICAL[key])
    try:
        body=get(URL+'?'+urlencode({'user':'play','query':q}),70_000_000)
        for line in body.splitlines():
            assert json.loads(line)['number']>0
        stamp.update(sha256=sha(body),rows=body.count(b'\n'))
        path.write_bytes(body)
    except Exception as e:
        stamp['error']=str(e)[:200]
        if hasattr(e,'read'):
            print(e.read(200).decode('utf-8','replace'),flush=True)
    stamp['ended']=utc()
    save(path.with_suffix('.meta.json'),stamp)
    print(key,kind,stamp.get('error',stamp.get('rows')),flush=True)
    time.sleep(2)
    if stamp.get('error') and '429' in stamp['error']:
        raise SystemExit('quota; stop')


if __name__=='__main__':
    for key in sys.argv[1:]:
        if key!='p01':
            for kind in ['issues','prs']:
                download(key,kind)
