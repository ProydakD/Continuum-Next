from pathlib import Path
import sys, hashlib, subprocess, json, os
sys.path[:0]=[str(Path.cwd()),str(Path.cwd()/'tests')]
from test_review_scope import WorktreeReview,git
from continuum_next.projects import resolve_project
from continuum_next.review_scope import branch_identity
def snap(c):
    obj=resolve_project(c.exp,c.home)
    log=obj.location.common/'logs/refs/heads/experiment'
    s=log.stat()
    return dict(inode=s.st_ino,identity=branch_identity(obj,obj.revision),birth=subprocess.check_output(['stat','--format=%w',log]).decode().strip(),first=hashlib.sha256(log.read_bytes().splitlines()[0]).hexdigest())
for _ in range(5):
    c=WorktreeReview('test_boundaries')
    try:
        c.setUp()
        before=snap(c)
        try:
            c.test_boundaries()
            result='PASS'
        except AssertionError as a:result=str(a)
        after=snap(c)
        print(json.dumps(dict(before=before,after=after,result=result)))
    finally:c.doCleanups()
