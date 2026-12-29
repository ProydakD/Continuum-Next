"""Проверка формата одного слепого голоса S200 без чтения оценок другой стороны."""
import argparse
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,filehash,rows,uniq
import judges


def validate(role):
    check(role in ('fresh_a','fresh_b','fresh_c'),'role')
    index=judges.cases(ROOT,'freshpanel')
    target=index if role!='fresh_c' else uniq(rows(ROOT/'private/disputes/freshpanel/ids.jsonl'))
    assessment=judges.read_judge(ROOT,role,index,target)
    check(all(set(v['prior_ids'])<=set(index[k]['context']) for k,v in assessment.items()),
          'only displayed prior tasks may be cited')
    print(role,'valid',len(assessment),'of',len(index),filehash(ROOT/'roles'/role/'verdicts.jsonl'))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('role')
    validate(a.parse_args().role)
