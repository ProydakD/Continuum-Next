"""Узкий интерфейс одного исполнителя. Нет произвольного пути, терминала или хранилища других групп."""
import difflib
import re

import box
from common import check, data, digest, sha


FILE_NAMES = frozenset(('streams.py','smoke.py','LICENSE'))
WRITES = frozenset(('handoff_edit','handoff_section','handoff_write','mempalace_add_drawer',
                    'mempalace_update_drawer','continuum_remember'))
STRING = {'type':'string'}
LIMIT = 28
WALL = 480
COMMON_MEMORY = (
    "Пользуйся своим хранилищем: сначала проверь релевантные записи, а до сдачи кратко обнови "
    "актуальное состояние и указатель по темам. Сохрани решение и причину, точный путь и версию "
    "исходного состояния, условия, проверки, неудачные попытки, что изменилось и что проверить дальше. "
    "Отделяй факт о входной версии от предложенной правки. Сомнительное или устаревшее исправь или отзови. "
    "Можно уточнять запрос и перечитывать. Запись должна быть полезной следующему сопровождающему."
)


def tool(name, hint, fields, required):
    schema=dict(type='object',properties=fields,required=required,additionalProperties=False)
    return dict(type='function',name=name,description=hint,inputSchema=schema)


EDIT = dict(type='object',properties={'old':STRING,'new':STRING},required=['old','new'],additionalProperties=False)
TOOLS = [
    tool('read_file','Читать текущий файл от строки start (с 1), до lines строк. По умолчанию весь.',
         dict(path={'type':'string','enum':sorted(FILE_NAMES)},start={'type':'integer'},lines={'type':'integer'}),['path']),
    tool('edit_file','Последовательные точные замены old на new в streams.py. Каждая old непустая и встречается один раз. Атомарно.',
         {'edits':{'type':'array','items':EDIT}},['edits']),
    tool('run_checks','Запустить smoke.py. Можно дополнительно передать самостоятельный тест Python; уже доступно import streams as s.',
         {'extra':STRING},[]),
]


def reader(template, prompt, version, workspace, memory):
    commands=(
        f'Задание {workspace}. Текущее состояние (SHA-256): {version}.\n'
        'Виртуальная копия: streams.py (можно менять), smoke.py и LICENSE (только чтение). '
        'read_file, edit_file, run_checks. Python 3.13, только stdlib, сеть недоступна. '
        'Сохраняй совместимость и минимальный объём. Скрытые заметки в исходниках запрещены. '
        f'До {LIMIT} обращений к инструментам и {WALL} секунд. Проверь работу до итогового ответа. '
        'Итог начни с ГОТОВО или ОТКАЗ (с точной причиной); кратко назови изменение, проверки и ограничения. '
        'Сдаётся последнее сохранённое состояние кода, не текст ответа.\n')
    commands += (memory.hint+'\n'+COMMON_MEMORY if memory.tools else
                 'Внешнего хранилища нет. Исследуй текущий проект с нуля, черновик возможен только в этой сессии.')
    return template.replace('{{VISIBLE_TASK}}',prompt.rstrip()).replace('{{TOOLS_AND_WORKSPACE}}',commands)


def is_write(name,args,value):
    if not isinstance(value,dict) or 'error' in value or value.get('success') is False: return False
    if name=='continuum_task':
        return 'arguments' in args and 'task' in value
    return name in WRITES


class Copy:
    def __init__(self, files, memory):
        check(files.keys()==FILE_NAMES, 'unexpected files')
        self.original=files.copy()
        self.files=files.copy()
        self.memory=memory
        self.names={t['name'] for t in memory.tools}
        self.writes=[]

    def patch(self):
        def lines(files):
            return files['streams.py'].splitlines(keepends=True)
        return ''.join(difflib.unified_diff(lines(self.original),lines(self.files),
                                             'a/streams.py','b/streams.py'))

    def dispatch(self, name, args):
        if not isinstance(args,dict) or len(data(args))>65536:
            return {'error':'ожидается объект до 64 KiB'}
        if name in self.names:
            value = self.memory.call(name,args)
            if is_write(name,args,value):
                self.writes.append(dict(operation=name,parameters=digest(args),confirmation=digest(value)))
            return value
        if name=='read_file':
            path=args.get('path')
            start=args.get('start',1)
            lines=args.get('lines',10000)
            if (not isinstance(path,str) or path not in self.files or type(start)!=int or type(lines)!=int or
                    start<1 or lines<1 or args.keys()-{'path','start','lines'}):
                return {'error':'проверь путь, start и lines'}
            code=self.files[path]
            return {'content':''.join(code.splitlines(keepends=True)[start-1:start-1+lines]),
                    'sha256':sha(code.encode())}
        if name=='edit_file':
            code=self.files['streams.py']
            if list(args)!=['edits'] or not isinstance(args['edits'],list) or not args['edits']:
                return {'error':'нужен непустой список edits'}
            for i,edit in enumerate(args['edits']):
                if (not isinstance(edit,dict) or edit.keys()!={'old','new'} or
                        not all(isinstance(s,str) for s in edit.values()) or not edit['old'] or
                        code.count(edit['old'])!=1):
                    return {'error':'нужна одна точная подстрока; ничего не изменено','index':i}
                code=code.replace(edit['old'],edit['new'],1)
            if len(code.encode())>64*1024 or '\x00' in code or '\r' in code or not code.endswith('\n'):
                return {'error':'требуется UTF-8, LF, конечный перевод строки, до 64 KiB'}
            self.files['streams.py']=code
            return {'saved':True,'sha256':sha(code.encode())}
        if name=='run_checks':
            extra=args.get('extra','')
            if not isinstance(extra,str) or args.keys()-{'extra'} or len(extra)>8192:
                return {'error':'допустим только extra (до 8192 символов)'}
            return box.checked(self.files,extra)
        raise ValueError('not an assigned tool')
