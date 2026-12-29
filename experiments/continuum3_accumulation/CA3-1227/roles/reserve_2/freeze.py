"""Локальная опись, не внешняя подпись. Выполнять только после окончательного прогона."""
from common import HERE, sha

if __name__=='__main__':
    files=sorted(p for p in HERE.iterdir() if p.is_file() and p.name!='SHA256SUMS')
    assert all(p.suffix in {'.py','.md','.json'} for p in files)
    for p in files:
        body=p.read_bytes()
        assert body.endswith(b'\n') and not body.startswith(b'\xef\xbb\xbf') and b'\r' not in body
        assert '?'*3 not in body.decode('utf-8')
    manifest=''.join(f'{sha(p.read_bytes())}  {p.name}\n' for p in files)
    path=HERE/'SHA256SUMS'
    path.write_text(manifest,encoding='utf-8',newline='\n')
    print(len(files),'public files',sha(path.read_bytes()))
