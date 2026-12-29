"""Автономное оглавление и чтение тех же OWNER и REPORT без сценариев и внешних ресурсов."""
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import urlsplit
from facts import check, parse
from integrity import candidate
from report_style import CSS


INLINE=re.compile(r'(?P<c>\x60[^\x60\n]+\x60)|(?P<b>\*\*[^\n]*?\*\*)|'
                  r'(?P<a>\[[^\[\]\n]+\]\([^()\n]+\))')
HEADER=re.compile(r'^(#{2,4}) (.+)')
IMAGE=re.compile(r'^!\[([^\]\n]+)\]\(([^)]+\.svg)\)$')
LIST=re.compile(r'^(-|\d+\.) (.*)')
LINKS=(('OWNER.md','Итог'),('REPORT.md','Отчёт'),('DECISIONS.json','Решения'),
       ('RUN.md','Проверка'),('RESUME.md','Продолжение'))


def link(url):
    check(not re.search(r'[\x00-\x20\\]',url),'not a URL')
    tokens=urlsplit(url)
    if tokens.scheme:
        check(tokens.scheme=='https' and tokens.hostname and not tokens.username and not tokens.password
              and url.startswith('https://'),'invalid external link')
    else:
        check(not tokens.netloc and not tokens.query and '%' not in url,'invalid local link')
        if tokens.path:candidate(tokens.path)
        else:check(tokens.fragment,'empty link')
    return escape(url,quote=True)


def inline(text):
    chunks=[]
    last=0
    for m in INLINE.finditer(text):
        chunks.append(escape(text[last:m.start()]))
        if m['c']:chunks.append('<code>'+escape(m['c'][1:-1])+'</code>')
        if m['b']:chunks.append('<strong>'+inline(m['b'][2:-2])+'</strong>')
        if m['a']:
            label,url=m['a'][1:-1].split('](',1)
            chunks.append(f'<a href="{link(url)}" rel="noreferrer">{escape(label)}</a>')
        last=m.end()
    chunks.append(escape(text[last:]))
    return ''.join(chunks)


def matrix(lines,label):
    values=[[cell.strip() for cell in x[1:-1].split('|')]for x in lines]
    check(len(values)>1 and all(x.startswith('|') and x.endswith('|')for x in lines) and
          all(len(row)==len(values[0]) for row in values) and
          all(re.fullmatch(r':?-+:?',s) for s in values[1]),'unrecognized table')
    head=''.join('<th scope="col">'+inline(h)+'</th>'for h in values[0])
    body=[]
    for row in values[2:]:
        cols=[]
        for i,col in enumerate(row):
            wide=' class="wide"' if i and len(col)>31 else ''
            cols.append('<td'+wide+'>'+inline(col)+'</td>')
        body.append('<tr>'+''.join(cols)+'</tr>')
    classes=['sheet']
    notes=[]
    if values[0][:2]==['k','Режим']:classes.append('pair-grid')
    if len(body)>20:
        classes.append('long')
        notes.append(f'<span>Строк: {len(body)}. Прокрутка внутри таблицы.</span>')
    if len(values[0])>5:notes.append('<span class="sideways">На узком экране можно прокручивать вправо.</span>')
    cue='<div class="hint">'+' '.join(notes)+'</div>' if notes else ''
    return (cue+'<div class="'+' '.join(classes)+'" tabindex="0" role="region" aria-label="'+escape(label)+'"><table>'
            '<thead><tr>'+head+'</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>')


def toc(headings):
    return '<nav aria-label="Разделы">'+'\n'.join(
        f'<a href="#part-{n}"><span class="number">{n:02}</span>{escape(text)}</a>'
        for n,text in enumerate(headings,1))+'</nav>'


def article(text):
    lines=text.splitlines()
    check(lines[0].startswith('# '),'report title')
    headings=[x[3:]for x in lines if x.startswith('## ')]
    pieces=[]
    i=1
    section=sub=0
    subheads={}
    label=lines[0][2:]
    while i<len(lines):
        line=lines[i]
        i+=1
        if not line:continue
        if line.startswith('|'):
            start=i-1
            while i<len(lines) and lines[i].startswith('|'):i+=1
            pieces.append(matrix(lines[start:i],label))
            continue
        if m:=HEADER.fullmatch(line):
            level=len(m[1])
            label=re.sub(r'\[([^]]+)\]\([^)]+\)',r'\1',m[2])
            if level==2:
                if section:pieces.append('</section>')
                section+=1
                sub=0
                subheads[section]=[]
                pieces.extend([f'<section class="chapter" id="part-{section}">',
                    f'<div class="chapter-counter"><span class="eyebrow">Раздел {section:02} / {len(headings):02}</span>'
                    '<a href="#top">Наверх ↑</a></div>',f'<h2>{inline(m[2])}</h2>',section])
            elif level==3:
                sub+=1
                subheads[section].append(f'<a href="#part-{section}-{sub}">{escape(label)}</a>')
                pieces.append(f'<h3 id="part-{section}-{sub}">{inline(m[2])}</h3>')
            else:pieces.append(f'<h4>{inline(m[2])}</h4>')
            continue
        if m:=IMAGE.fullmatch(line):
            src=link(m[2])
            label_text=escape(m[1])
            check(re.fullmatch('measurements/[a-z0-9]+/[a-z-]+[.]svg',src),'unexpected resource')
            pieces.append(f'<figure><a href="{src}"><img width="1240" height="1016" src="{src}" alt="{label_text}"></a>'
                          f'<figcaption>{label_text} · <a href="{src}">Рассмотреть график</a></figcaption></figure>')
            continue
        if m:=LIST.fullmatch(line):
            tag='ul' if m[1]=='-'else 'ol'
            pieces.extend([f'<{tag}>','<li>'+inline(m[2])+'</li>'])
            while i<len(lines)and (n:=LIST.fullmatch(lines[i]))and (n[1]=='-')==(m[1]=='-'):
                pieces.append('<li>'+inline(n[2])+'</li>')
                i+=1
            pieces.append(f'</{tag}>')
            continue
        check(not line.startswith(('#','![','\x60\x60\x60')),'unsupported report block')
        pieces.append('<p>'+inline(line)+'</p>')
    check(len(headings)==section>0,'missing chapters')
    pieces.append('</section>')
    def submenu(part):
        if not isinstance(part,int):return part
        links=subheads[part]
        return '<div class="toc">'+'\n'.join(links)+'</div>'if len(links)>=2 else ''
    return headings,'\n'.join(submenu(x)for x in pieces)


def metric(value):
    if value is None:return '—'
    tag=f'{value:+.2f}'.rstrip('0').rstrip('.').replace('.',',').replace('-','−') if value else '0'
    return tag+' п.п.'


def key_numbers(files):
    measures=parse(files['measurements/hist02/metrics.json'])['effects']
    if 'measurements/hist05/metrics.json' in files:
        second=parse(files['measurements/hist05/metrics.json'])['effects']
        def display(e,k):
            return metric(e[k] if k=='G' else e[k]['200'])
        pair=[('H','D − последние десять задач'),('M','D − пустой профиль'),('G','Рост разрыва с D10')]
        items=[]
        for code,title in pair:
            values=[]
            for key,source,label in (('hist02',measures,'SQLFluff'),('hist05',second,'ESLint')):
                values.append(f'<a href="measurements/{key}/probes.svg"><b>{display(source,code)}</b>{label}</a>')
            items.append(f'<div><small>{code} · {title}</small><div class="twins">{"".join(values)}</div></div>')
        return '<div class="keyfig both">'+''.join(items)+'</div>'
    stats=[('D − последние десять задач',metric(measures['H']['200']),'H · после 200-го шага'),
           ('D − пустой профиль',metric(measures['M']['200']),'M · после 200-го шага'),
           ('Изменение разрыва с D10',metric(measures['G']),'G · от 50 до 200')]
    return '<div class="keyfig">'+''.join(
        f'<div><small>{title}</small><b>{score}</b><a href="measurements/hist02/probes.svg">{desc}</a></div>'
        for title,score,desc in stats)+'</div>'


def brief(files):
    items=[s for s in files['OWNER.md'].decode().splitlines()if s]
    title,headline,scope=items[:3]
    verdict,lead=headline[2:].split('** ',1)
    check(title.startswith('# ') and headline.startswith('**'),'owner layout')
    questions=[]
    for i,chunk in enumerate(items[3:8],1):
        check(chunk.startswith(f'**{i}. '),'owner questions')
        head,body=chunk[2:].split('** ',1)
        questions.append(f'<div><dt>{escape(head)}</dt><dd>{inline(body)}</dd></div>')
    diagnostic,pro,con,change,links=items[8:]
    links=links.replace('[Отчёт в браузере](REPORT.html)','[К отчёту](#part-1)')
    return '\n'.join(['<header class="owner">',
        '<div class="tagline"><span class="eyebrow">Continuum 3.0 · отчёт владельцу</span>'
        '<span class="tag">Частичные данные · продукт 2.7.4</span></div>',
        f'<h1>{escape(verdict)}</h1>','<p class="lead">'+inline(lead)+'</p>',
        '<div class="eyebrow">По 8 новых задач после шага 200 · рост разрыва от 50 до 200</div>',key_numbers(files),
        '<p class="scope">'+inline(scope)+'</p>','<dl class="questions">','\n'.join(questions),'</dl>',
        '<p class="note">'+inline(diagnostic)+'</p>',
        '<div class="balance"><p>'+inline(pro)+'</p><p>'+inline(con)+'</p></div>',
        '<p>'+inline(change)+'</p>','<p>'+inline(links)+'</p>','</header>'])


class LinkCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs=set()
        self.ids=set()
        self.charts=0
        self.tables=0

    def handle_starttag(self,tag,attrs):
        check(tag in {'html','head','title','meta','style','body','main','aside','section','span','strong',
              'ul','ol','li','nav','details','summary','h1','h2','h3','h4','p','code','figure','figcaption',
              'div','a','img','table','thead','tbody','th','tr','td','header','dl','dt','dd','small',
              'b','footer'},'unexpected HTML element')
        for k,v in attrs:
            check(not k.startswith('on') and k not in ('style','srcset'),'dynamic markup')
            if k=='id':
                check(v not in self.ids,'duplicate id')
                self.ids.add(v)
            if k in ('href','src'):
                link(v)
                self.refs.add(v)
            if k=='src':
                check(tag=='img' and re.fullmatch('measurements/[a-z0-9]+/[a-z-]+[.]svg',v),'not local')
                self.charts+=1
        if tag=='table':self.tables+=1

    def validate(self,root,files):
        for ref in self.refs:
            if ref.startswith('https://'):continue
            if ref.startswith('#'):
                check(ref[1:]in self.ids,'dangling navigation: '+ref)
                continue
            path=candidate(ref.partition('#')[0])
            check(path=='REPORT.html' or path in files or (root/path).is_file(),'missing link '+path)
        return len(self.refs)


def build(root,files):
    text=files['REPORT.md'].decode()
    headings,body=article(text)
    chapters=toc(headings)
    download='<div class="download">'+' '.join(f'<a href="{u}">{k}</a>'for u,k in LINKS)+'</div>'
    result='\n'.join(['<!doctype html>','<html lang="ru"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">""",
        '<meta name="referrer" content="no-referrer">',
        '<title>Continuum 3.0 · Окупается ли накопленная память</title>',
        '<style>'+CSS+'</style></head>','<body id="top"><div class="shell">',
        '<aside><a class="brand" href="#top"><span class="mark" aria-hidden="true"></span>Continuum</a>',
        '<div class="cap">CA3-1227 · материалы</div>',download,'<div class="cap">Отчёт по разделам</div>',
        chapters,'</aside><main>',brief(files),'<details class="contents"><summary>Перейти к разделу отчёта</summary>',
        chapters,download,'</details>',body,
        '<footer><a href="#top">Наверх ↑</a> · CA3-1227 · Локальная копия. Проверяйте целостность по внешней сумме архива.</footer>',
        '</main></div></body></html>',''])
    parsed=LinkCheck()
    parsed.feed(result)
    parsed.close()
    parsed.validate(root,files)
    check(parsed.tables==len(re.findall(r'(?m)^\| :?-+',text)) and
          parsed.charts==len(re.findall(r'(?m)^!\[',text)),'missing tables or charts')
    return result.encode()
