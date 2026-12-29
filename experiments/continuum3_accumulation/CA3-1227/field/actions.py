"""Брокер виртуальной одноразовой копии. Никаких путей из запроса на диске."""
import difflib
import re
from pathlib import PureWindowsPath
from common import check, data, digest, sha

LIMIT=32
WALL=360
READ_MAX=12000
PATCH_LINES=220
PATCH_FILES=5
WRITES = frozenset(('handoff_edit','handoff_section','handoff_write','mempalace_add_drawer',
                    'mempalace_update_drawer','continuum_remember'))
STRING={'type':'string'}
INTEGER={'type':'integer'}


def obj(props,*keys):
    return dict(type='object',properties=props,required=list(keys),additionalProperties=False)


def tool(name, hint, props,*keys):
    return dict(type='function',name=name,description=hint,inputSchema=obj(props,*keys))


EDIT=obj(dict(path=STRING,old=STRING,new=STRING),'path','old','new')
TOOLS=[
    tool('browse','Поиск подстроки без регистра в файлах (query) или список путей (без query). '
         'Фильтр по подстроке в пути: path. skip — число пропущенных совпадений; context до 8 строк.',
         dict(query=STRING,path=STRING,skip=INTEGER,context=INTEGER)),
    tool('read_file','Читать диапазон строк start..end включительно с 1. По умолчанию от начала; до 12000 символов за раз.',
         dict(path=STRING,start=INTEGER,end=INTEGER),'path'),
    tool('edit_file','Атомарные точные замены в файлах: непустая old встречается ровно один раз; '
         'поддерживает несколько замен по порядку. Все поля — строки.',
         {'edits':{'type':'array','items':EDIT}},'edits'),
    tool('run_checks','Проверка видимой копии с правками. Можно передать собственный тест extra (до 8192 байт).',
         {'extra':STRING})
]
COMMON_MEMORY=(
    'В начале поищи относящиеся к делу сведения. Проверь их на текущих файлах. До сдачи кратко обнови '
    'состояние и указатели по темам. Сохрани решение и причину, точный путь и версию входа, условия, проверки, '
    'неудачные попытки, что изменилось и что проверить дальше. Не путай предложение с принятым изменением. '
    'Исправь или отзови устаревшие сведения. Уточнение поиска и повторное чтение разрешены. '
    'Условия описывай через свойства кода или окружения, без случайного номера задания. '
    'Обычно достаточно одного тематического абзаца до 100 слов. Для самостоятельной правки не нужна '
    'отдельная процедура управления проектом. Используй точечные обновления, когда они уместны.'
)


def reader(template,prompt,version,workspace,memory,hints):
    commands=(
        f'Задание {workspace}. SHA-256 исходного состояния: {version}.\n{hints.strip()}\n'
        'Изолированная виртуальная копия. browse, read_file, edit_file, run_checks. '
        'Внешняя сеть, история Git и скрытые заметки в исходниках запрещены. '
        f'Не более {PATCH_FILES} файлов, суммарно до {PATCH_LINES} строк (добавленные плюс удалённые). '
        f'Общий предел {LIMIT} действий и {WALL} секунд с подготовкой и проверкой. '
        'Начни с узкого поиска; читай существенные фрагменты. Затем внеси и проверь краткую правку. '
        'Счётчик после действия показывает оставшиеся обращения и секунды. Оставь время на сдачу. '
        'Сдаётся только последнее сохранённое состояние кода. Ответ с ГОТОВО или ОТКАЗ (с причиной), '
        'что изменилось, какие проверки выполнены и ограничения, до 100 слов.\n')
    commands+=(memory.hint+'\n'+COMMON_MEMORY if memory.tools else
               'Внешнего хранилища нет. Исследуй текущий проект с нуля, черновик возможен только в этой сессии.')
    check(template.count('{{VISIBLE_TASK}}')==template.count('{{TOOLS_AND_WORKSPACE}}')==1,'unknown reader')
    return template.replace('{{TOOLS_AND_WORKSPACE}}',commands).replace('{{VISIBLE_TASK}}',prompt.rstrip())


def validate_blobs(blobs,allowed):
    check(blobs and allowed and set(allowed)<=blobs.keys() and len(set(allowed))==len(allowed),'empty or duplicate scope')
    check(len({key.casefold() for key in blobs})==len(blobs),'case collisions')
    for path,body in blobs.items():
        parts=path.split('/')
        check(len(path)<=150 and re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_./+@~=-]*',path) and
              all(p and not p.startswith('.') and not p.endswith('.') and not PureWindowsPath(p).is_reserved()
                  for p in parts), 'unsafe visible path')
        check(not any(p.casefold() in ('node_modules','__pycache__','passwords','secrets') for p in parts),'invalid material')
        check(type(body)==bytes and b'\0' not in body and len(body)<2_000_000,'binary/large file')
        body.decode('utf8')
    return {path:sha(body) for path,body in blobs.items()}


def is_write(name,args,value):
    if not isinstance(value,dict) or 'error' in value or value.get('success') is False: return False
    if name=='continuum_task':
        return 'arguments' in args and 'task' in value
    return name in WRITES


def udiff(path,old,new):
    lines=difflib.unified_diff(old.splitlines(keepends=True),new.splitlines(keepends=True),'a/'+path,'b/'+path)
    return ''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n' for line in lines)


def changed_lines(old,new):
    m=difflib.SequenceMatcher(None,old.splitlines(keepends=True),new.splitlines(keepends=True))
    return sum(i2-i1+j2-j1 for tag,i1,i2,j1,j2 in m.get_opcodes() if tag!='equal')


class Copy:
    def __init__(self,files,allowed,memory,public):
        self.original=files.copy()
        self.files=files.copy()
        self.editable=frozenset(allowed)
        self.memory=memory
        self.names={t['name'] for t in memory.tools}
        self.writes=[]
        self.public=public

    def edits(self):
        return {p:self.files[p] for p in sorted(self.editable) if self.original[p]!=self.files[p]}

    def patch(self):
        return ''.join(udiff(p,self.original[p],value) for p,value in self.edits().items())

    def browse(self, query='', path='', skip=0, context=0):
        if (type(query)!=str or type(path)!=str or type(skip)!=int or type(context)!=int or
            not (0<=context<=8 and skip>=0)):
            return {'error':'проверь path/query, skip и context'}
        out=[]
        remaining=READ_MAX
        for key in sorted(self.files):
            if path.casefold() not in key.casefold(): continue
            if query:
                lines=self.files[key].splitlines()
                indices=(i for i,line in enumerate(lines) if query.casefold() in line.casefold())
            else:
                indices=(None,)
            for i in indices:
                if skip:
                    skip-=1
                    continue
                hit=dict(path=key,editable=key in self.editable)
                if i is not None:
                    left=max(0,i-context)
                    hit.update(line=i+1,start=left+1,content='\n'.join(
                        s[:320] for s in lines[left:i+context+1]))
                remaining-=len(data(hit))
                if out and (len(out)>=100 or remaining<0):
                    return dict(hits=out,more=True)
                out.append(hit)
        return dict(hits=out,more=False)

    def read_file(self,path,start=1,end=None):
        if (type(path)!=str or path not in self.files or type(start)!=int or start<1 or
                (end is not None and (type(end)!=int or end<start))):
            return {'error':'проверь путь и границы'}
        code=self.files[path]
        lines=code.splitlines(keepends=True)
        requested=''.join(lines[start-1:end])
        content=requested[:READ_MAX]
        return dict(content=content,partial=len(requested)>READ_MAX,lines=len(lines),
                    editable=path in self.editable,sha256=sha(code.encode()))

    def edit_file(self,edits):
        if not isinstance(edits,list) or not edits or len(edits)>100:
            return {'error':'нужен непустой список edits до 100 элементов'}
        draft=self.files.copy()
        for i,edit in enumerate(edits):
            if (not isinstance(edit,dict) or edit.keys()!={'path','old','new'} or
                not all(isinstance(s,str) for s in edit.values()) or not edit['old'] or
                edit['path'] not in self.editable or '\x00' in edit['new']):
                return {'error':'проверь путь, old и new; правки не внесены','index':i}
            path=edit['path']
            if draft[path].count(edit['old'])!=1:
                return {'error':'нужна одна точная подстрока; ничего не изменено','index':i}
            draft[path]=draft[path].replace(edit['old'],edit['new'],1)
        changes={p:code for p,code in draft.items() if self.original[p]!=code}
        if len(changes)>PATCH_FILES or sum(changed_lines(self.original[p],s) for p,s in changes.items())>PATCH_LINES:
            return {'error':'превышен размер изменений; правки не внесены'}
        self.files=draft
        return dict(saved=True,sha256={p:sha(changes[p].encode()) for p in changes})

    def run_checks(self,extra=''):
        if type(extra)!=str or len(extra.encode())>8192 or '\0' in extra:
            return {'error':'нужна строка до 8 KiB'}
        result=self.public({p:s.encode() for p,s in self.edits().items()},extra)
        check(isinstance(result,dict) and type(result.get('ok'))==bool and
              type(result.get('output'))==str, 'invalid test receipt')
        return dict(ok=result['ok'],output=result['output'][:10000],partial=len(result['output'])>10000)

    def dispatch(self,name,args):
        if not isinstance(args,dict) or len(data(args))>65536:
            return {'error':'ожидается объект до 64 KiB'}
        if name in self.names:
            value=self.memory.call(name,args)
            if is_write(name,args,value):
                self.writes.append(dict(operation=name,parameters=digest(args),confirmation=digest(value)))
            return value
        schema=next(t['inputSchema'] for t in TOOLS if t['name']==name)
        if args.keys()-schema['properties'].keys() or set(schema['required'])-args.keys():
            return {'error':'проверь названия параметров'}
        return getattr(self,name)(**args)
