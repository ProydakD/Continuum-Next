"""Изолированное наблюдение первых барьеров RuleTester без изменения исторического оценщика."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import argparse
import json
from pathlib import Path
import sys
import time
ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path[:0] = [str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check, digest, emit, filehash, load, sha
import esl_samples as samples
import esl_recheck as review

# Наблюдатель срабатывает после выхода из callback. Стек и сообщение не покидают контейнер.
MARKER = b'        result.suite.failed++;'
OBSERVER = r"""
{const txt = String(err.message);
 const why =
 /^Should have (no|\d+) errors? but had \d+\b/.test(txt) ? "count" :
 /^(?:Error Suggestion|Error should have [^\n]*suggestion|Suggestion |Expected the applied suggestion|A fatal parsing error occurred in suggestion|The output of a suggestion)/i.test(txt) ? "suggestion" :
 /^(?:Error can not use 'messageId'|Invalid messageId|messageId .*does not match expected messageId)/.test(txt) ? "message_id" :
 /^(?:Error message should|Hydrated message |Expected error message)/.test(txt) ||
 /\bat assertMessageMatches \(/.test(String(err.stack||"")) ? "message" :
 /^Error (line|column) should be/.test(txt) ? "begin" :
 /^Error (endLine|endColumn) should be/.test(txt) ? "end" :
 /^Error type should be/.test(txt) ? "node" :
 /^Error rule name/.test(txt) ? "rule" :
 /^(?:Expected no autofixes|Autofix output|Output is incorrect|A fatal parsing error occurred in autofix|The rule fixed the code|Test property 'output' matches)/.test(txt) ? "fix" :
 /^(?:Configuration for rule .* is invalid|ESLint configuration in rule-tester is invalid)/.test(txt) ? "config" :
 /^A fatal parsing error/.test(txt) ? "parse" :
 err.name==="AssertionError" || err.code==="ERR_ASSERTION" ? "assertion" : "other";
 (result.marks ??= []).push([result.suite.run,why,hash(err.message)]);}
""".replace('\n',' ').encode('ascii')


def instrument(evaluator):
    check(evaluator.count(MARKER)==1 and b'result.marks' not in evaluator,
          'ESLint: точка сбора сведений неоднозначна')
    return evaluator.replace(MARKER, MARKER + OBSERVER)


def summarize(bridge, answer):
    marks = answer.pop('marks', [])
    runs, contract = answer.get('suite', {}), answer.get('contract', [])
    if ('error' in answer or 'infrastructure' in answer or 'run' not in runs
            or 'failed' not in runs or not isinstance(contract,list)
            or not all(isinstance(v,dict) and type(v.get('pass')) is bool for v in contract)):
        return dict(status='incomplete')
    return dict(status='observed',runs=runs['run'],failed=runs['failed'],marks=marks,
                first=runs.get('first',{}).get('hash'),vectors=len(contract),
                passed=sum(v['pass'] for v in contract),result=bridge._sha(bridge._encode(answer)))


class Source:
    def __init__(self):
        import witness
        self.bridge,self.helper = witness.resolved('p05')

    @lru_cache(maxsize=12)
    def source(self, key, visible, new):
        bridge = self.bridge
        item = dict(key=key,visible=visible)
        prior = samples.check_visible(bridge,item)
        card,_,_ = bridge._card(key)
        path = bridge.BASE/card['meta']
        setup = json.loads(bridge._read(path,card['meta_sha']))['check']
        check(bridge._sha(bridge._encode(setup))==card['field_judge'] and card['runs']==new,
              'ESLint: смена проверочного кода')
        h = card['harness']
        evaluator = instrument(bridge._read(bridge.FIELD/h,setup['harness'][h]))
        job = setup['admission']
        suite = bridge._read(path.parent/'hidden'/job['suite'],setup['suite_sha'])
        check(job['suite'] in prior and len(job['vectors'])==1,'ESLint: нет исходного теста')
        return card,evaluator,job,prior[job['suite']],suite

    def prepare(self,item,state,version):
        key = item['key']
        card,evaluator,job,old,new = self.source(key,item['visible'],item['new'])
        changes = samples.local_changes(ROOT,self.bridge,self.helper,item,state)
        files = self.bridge._apply(key,changes)
        check(files[job['suite']] == old, 'ESLint: правка теста')
        if version=='new':
            files[job['suite']] = new
        else:
            check(version=='old','ESLint: выбор набора')
            job = dict(job,vectors=[])
        files['input.json'] = self.bridge._encode(job)
        assets = digest(dict(container=card['image'], runtime=card['runtime'], harness=sha(evaluator),
                             suite=sha(files[job['suite']]),spec=sha(files['input.json']),
                             visible=item['visible'], edit=state['edit']))
        return card,files,evaluator,assets,len(job['vectors'])

    def measure(self, item, state, version, attempt, save=True):
        from common import durable
        pos = review.coords(item,state,version,attempt)
        path = ROOT/'work/esl-suites'/(digest(pos)+'.json')
        card,files,evaluator,assets,n = self.prepare(item,state,version)
        if save and path.exists():
            r = load(path)
            check(r['assets']==assets,'ESLint: входы сохранённого запуска изменились')
            review.validate_trial(r,item,state,version,attempt)
            return r
        before,clock = time.time_ns()//1000000, time.perf_counter_ns()
        try:
            raw,_ = self.bridge._execute(card,files,evaluator)
            ans = self.bridge._parse(raw,'RESULT:',n)
            obs = summarize(self.bridge,ans)
        except self.bridge.CandidateError:
            obs = dict(status='terminated')
        except self.bridge.InfrastructureError:
            obs = dict(status='container')
        r = dict(pos,assets=assets,observation=obs,start_ms=before,ms=(time.perf_counter_ns()-clock)//1000000)
        review.validate_trial(r,item,state,version,attempt)
        if save:
            durable(path,emit([r]))
        return r


def main():
    from common import durable
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=('check-inputs','control','execute-local','verify-assets'))
    cli.add_argument('--threads',type=int,choices=(1,2,3,4),default=2)
    args = cli.parse_args()
    check(Path.cwd() == ROOT,'Запускать только в исходной лаборатории')
    src = Source()
    if args.mode == 'control':
        items = samples.design(ROOT)
        for t in (1,68,124):
            item = items[t-1]
            for state in item['states'][:2]:
                for version in ('old','new'):
                    rec = src.measure(item,state,version,1,False)
                    status = review.validate_trial(rec,item,state,version,1)
                    print(t,state['arm'],version,status,rec['observation'].get('failed'))
                    check(status=='ok','ESLint: контроль сбора')
        return
    items = review.read_plan(ROOT)
    dest = ROOT/'export'/samples.RUN/review.TRIALS
    if args.mode in ('check-inputs','verify-assets'):
        from facts import rows
        records = rows(dest) if args.mode=='verify-assets' else None
        for n,job in enumerate(review.jobs(items),1):
            if records is not None:
                check(records[n-1]['assets']==src.prepare(*job[:3])[3], 'ESLint: хеш материалов')
                review.validate_trial(records[n-1],*job)
            elif job[-1]==1:
                src.prepare(*job[:3])
        print(n,'checked')
        return
    check(not dest.exists() and (ROOT/'journal/js-suites-inputs.json').is_file(),
          'ESLint: требуется зафиксированный план без итоговой выгрузки')
    jobs = list(review.jobs(items))
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        results = []
        for n,r in enumerate(pool.map(lambda j:src.measure(*j),jobs),1):
            results.append(r)
            if n%240==0 or n==len(jobs):
                print('prepared',n,'of',len(jobs),flush=True)
    rep = review.assess(items,results)
    durable(dest,emit(results))
    print(rep['states'],filehash(dest))


if __name__=='__main__':
    main()
