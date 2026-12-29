"""Различение с неизменной отрицательной альтернативой, в том числе отказы переноса."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import anchors


class Transfer(unittest.TestCase):
    def setUp(self):
        self.ref=b'one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nnine\nten\n'
        self.neg=self.ref.replace(b'four\n',b'absent\nextra\n')

    def test_self(self):
        self.assertEqual(anchors.relocate(self.ref,self.neg,self.ref),(self.neg,'transferred'))

    def test_line_boundaries(self):
        later=self.ref.replace(b'two\n',b'pretwo\n')
        self.assertEqual(anchors.relocate(self.ref,self.neg,later),(None,'not_found'))

    def test_preserve_nonlocal(self):
        at_before=b'prefix\n'+self.ref+b'other\n'
        after=b'prefix\n'+self.neg+b'other\n'
        self.assertEqual(anchors.relocate(self.ref,self.neg,at_before),(after,'transferred'))

    def test_duplicate(self):
        self.assertEqual(anchors.relocate(self.ref,self.neg,self.ref*2),(None,'ambiguous'))

    def test_insert_and_delete(self):
        for v in [b'again\n'+self.ref,self.ref+b'eleven\n',self.ref[4:],self.ref[:-4]]:
            self.assertEqual(anchors.relocate(self.ref,v,self.ref),(v,'transferred'))

    def test_no_relaxation_in_whitespace(self):
        for sep in (b'\r\n',b'\n '):
            self.assertEqual(anchors.relocate(self.ref,self.neg,self.ref.replace(b'\n',sep)),(None,'not_found'))

    def test_one_missing_aborts_all(self):
        pairs={'a':(self.ref,self.neg),'b':(self.ref,self.neg)}
        self.assertEqual(anchors.project(pairs,{'files':{'a':'ok'}},lambda h:self.ref),({},'missing_path'))

    def test_no_reordering(self):
        variant=b'first\n'+self.ref[4:-4]+b'end\n'
        got=anchors.relocate(self.ref,variant,self.ref*1)[0]
        self.assertEqual(got,variant)
        self.assertEqual(anchors.relocate(self.ref,variant,b''.join(
            self.ref.splitlines(True)[5:]+self.ref.splitlines(True)[:5])),(None,'different_order'))

    def test_comparison(self):
        result=anchors.compare_files({'a':'1','b':'2','c':'3'},{'a','b','c'},{'a':'2','b':'2'})
        self.assertEqual(result,dict(same=1,changed=1,absent=1,all_same=False))


class Sensitivity(unittest.TestCase):
    def test_insufficient(self):
        for origin,case,eligible,expected in [
           ('passes','mismatch',True,'discriminates'),('passes','passes',True,'does_not_discriminate'),
           ('passes','runtime',True,'cannot_classify'),('passes','unstable',True,'cannot_classify'),
           ('passes','infra',True,'cannot_classify'),('passes','timeout',True,'cannot_classify'),
           ('mismatch','mismatch',True,'not_confirmed_at_source'),('runtime','mismatch',True,'not_confirmed_at_source'),
           ('passes',None,False,'not_eligible'),('passes',None,True,'not_transferable')]:
            e=dict(positive=dict(state=origin),negative=dict(state=case) if case else None,eligible=eligible)
            self.assertEqual(anchors.classify_result(e),expected)


if __name__=='__main__':unittest.main()
