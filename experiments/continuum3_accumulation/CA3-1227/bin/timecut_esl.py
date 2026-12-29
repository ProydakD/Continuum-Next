"""Фиксация административного среза исключительно при остановленном диспетчере."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from diagnostic_cut import capture

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--stopped',action='store_true',required=True)
    a.add_argument('--reason',choices=['completed','time','resource'],required=True)
    a.add_argument('--resource-ready',action='store_true',help='только после отдельной проверки включённой ёмкости')
    args=a.parse_args()
    capture(ROOT,args.reason,args.resource_ready)
