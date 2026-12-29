"""Независимая bare-копия для сверки родства, не источник контрольных задач."""
from common import GIT, PRIVATE, git, run, save, utc

URL='https://github.com/more-itertools/more-itertools.git'
TAG='v10.7.0'
if __name__=='__main__':
    dest=GIT/'dev.git'
    if not dest.exists():
        run('clone','--bare','--single-branch','--branch',TAG,'--no-tags','--quiet','--template=',URL,str(dest))
    head=git('dev','rev-parse','HEAD').decode().strip()
    assert head=='28ab73678adc39eacc2610bd67c1c4a37def6c28'
    save(PRIVATE/'dev.git.json',dict(project='dev',head=head,repo='more-itertools/more-itertools',
         branch=TAG,roots=git('dev','rev-list','--max-parents=0',head).decode().splitlines(),
         shallow=git('dev','rev-parse','--is-shallow-repository').decode().strip(),ended=utc()))
