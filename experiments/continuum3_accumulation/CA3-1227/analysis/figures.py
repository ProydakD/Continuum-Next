"""Статическая векторная графика без сценариев, внешних ресурсов и сырых текстов участников."""
from collections import defaultdict
from html import escape
import math
from facts import K,MONEY_SCALE
from stats import MAIN,pp

INK='#182c40'
PALETTE={'A':'#556879','B':'#00796a','C':'#a75b00','D':'#3e48b0','H':'#3e48b0','M':'#047c68'}
DASH={'A':'6 5','B':'','C':'3 5','D':'','H':'','M':'5 4'}


def number(n):
    if n is None:return '—'
    s=f'{n:.3f}'.rstrip('0').rstrip('.') if abs(n)<100 else f'{n:.0f}'
    return (s if s!='-0' else '0').replace('.',',')


class Figure:
    def __init__(self,title,note,foot,legend):
        self.body=['<svg xmlns="http://www.w3.org/2000/svg" width="1240" height="1016" '
                   'viewBox="0 0 1240 1016" role="img" aria-labelledby="name detail">',
                   '<title id="name">'+escape(title)+'</title><desc id="detail">'+escape(note+' '+foot)+'</desc>',
                   '<rect width="1240" height="1016" fill="#f3f6f7"/>',
                   '<g font-family="Segoe UI, Arial, sans-serif" fill="'+INK+'">']
        self.text(42,49,title,27,'start',INK,700)
        self.text(42,81,note,16)
        self.text(42,985,foot,15)
        for offset,code,meaning in legend:
            self.segment(offset,110,offset+31,110,PALETTE[code],3,DASH[code])
            self.text(offset+42,115,code+' · '+meaning,15,'start',PALETTE[code],600)

    def text(self,x,y,label,size=14,anchor='start',color=INK,weight=400):
        self.body.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" font-size="{size}" '
                         f'font-weight="{weight}" fill="{color}">{escape(str(label))}</text>')

    def segment(self,x1,y1,x2,y2,color,width=1,dash=''):
        self.body.append(f'<path d="M{x1:.2f},{y1:.2f} L{x2:.2f},{y2:.2f}" stroke="{color}" '
                         f'stroke-width="{width}" fill="none" stroke-dasharray="{dash or "none"}"/>')

    def plot(self,i,title,unit,ticks,lines,domain=None,marks=False):
        left=32+(i%2)*594
        top=135+(i//2)*274
        self.body.append(f'<rect x="{left}" y="{top}" width="580" height="260" rx="10" fill="#fff"/>')
        self.text(left+21,top+32,title,17,'start',INK,600)
        self.text(left+560,top+32,unit,13,'end','#506477')
        values=[y for pairs in lines.values() for _,y in pairs if y is not None]
        discrete=unit in ('штук','подтверждено ≥','задач','случаев')
        if domain is None and (not values or all(v==0 for v in values)):
            domain=(-2,2,4) if unit in ('задач','случаев') else (0,2,2)
        if domain is None:
            vmin=min([0,*values])
            vmax=max([0,*values])
            interval=(vmax-vmin)/4 or .25
            power=10**math.floor(math.log10(interval))
            step=next(k*power for k in (1,1.25,1.5,2,2.5,3,4,5,6,8,10) if k*power>=interval)
            if discrete:step=max(1,math.ceil(step))
            lower=math.floor(vmin/step)*step
            upper=max(lower+step,math.ceil(vmax/step)*step)
            domain=(lower,upper,round((upper-lower)/step))
        lo,hi,bins=domain
        x0=left+72
        y0=top+221
        xx=lambda t:x0+475*(t-ticks[0][0])/(ticks[-1][0]-ticks[0][0])
        yy=lambda v:y0-161*(v-lo)/(hi-lo)
        for j in range(bins+1):
            t=lo+(hi-lo)*j/bins
            self.segment(x0,yy(t),x0+475,yy(t),'#90a4b7' if abs(t)<1e-10 else '#dee5ea')
            self.text(x0-10,yy(t)+4,number(t),13,'end','#51697b')
        for t,label in ticks:
            if len(ticks)>5 and label in (10,25,50,100,200):
                self.segment(xx(t),y0-161,xx(t),y0,'#e1e9ed',1,'3 4')
            self.segment(xx(t),y0,xx(t),y0+5,'#90a4b7')
            self.text(xx(t),y0+22,label,13,'middle','#51697b')
        if not values:
            self.text(left+310,top+135,'Нет полных наблюдений',15,'middle','#62788b')
        if values and len(set(values))==1 and len({tuple(seq) for seq in lines.values()})==1:
            # При точном совпадении линии перекрывают друг друга. Отметить факт, не раздвигая значения.
            if unit=='из 8':
                label='В обоих сравнениях: '+number(values[0])+' из 8'
            elif set(lines)=={'H','M'}:
                label='H = M = '+number(values[0])+' п.п.'
            else:
                label='Все серии: '+number(values[0])+('%' if unit=='%' else '')
            self.text(left+311,top+(103 if yy(values[0])>top+130 else 170),label,16,'middle',INK,600)
        for tag,pairs in lines.items():
            previous=None
            visible=sum(y is not None for t,y in pairs)
            for t,y in pairs:
                if y is None:
                    previous=None
                    continue
                x,z=xx(t),yy(y)
                if previous:
                    self.segment(*previous,x,z,PALETTE[tag],2.35,DASH[tag])
                if marks or visible==1:
                    if tag in ('H','M'):
                        radius=6 if tag=='H' else 3.7
                    else:
                        subsequent=list(lines)[list(lines).index(tag)+1:]
                        overlap=sum((t,y) in lines[name] for name in subsequent)
                        radius=4.3+2.6*overlap
                    self.body.append(f'<circle cx="{x:.2f}" cy="{z:.2f}" r="{radius}" stroke="#fff" '
                                     f'stroke-width="1" fill="{PALETTE[tag]}"/>')
                previous=x,z

    def render(self):
        return ('\n'.join(self.body)+'\n</g></svg>\n').encode()


def main_series(observations):
    groups=defaultdict(list)
    for r in observations:
        if r['role']=='main':groups[r['arm']].append(r)
    count=min(len(groups[k]) for k in MAIN)
    table=defaultdict(dict)
    for a in MAIN:
        good=0
        elapsed=0
        known_receipts=0
        shadow=0
        calls=0
        maintenance=0
        n_events=0
        annotations=0
        known_tokens=0
        tokens=0
        for r in groups[a][:count]:
            n=r['step']
            good+=r['accepted']
            elapsed+=r['elapsed']
            calls+=r['mem_calls']
            maintenance+=r['mem_ms']+r['setup_ms']+r['close_ms']+r['copy_ms']
            charge=r['recorded']
            if charge['shadow'] is not None:
                shadow+=charge['shadow']
                known_receipts+=1
            if None not in (charge['input'],charge['output']):
                tokens+=charge['input']+charge['output']
                known_tokens+=1
            stale=r['human']['stale']
            if stale is not None:
                n_events+=stale
                annotations+=1
            table[a][n]=dict(success=pp(good,n),good=good,elapsed=elapsed/60000,bytes=r['profile_bytes'],
                             mcp=calls,traffic=maintenance/1000,stale=(n_events if annotations else None),
                             tokens=tokens/1e6 if known_tokens else None,
                             shadow=shadow/MONEY_SCALE if known_receipts else None,failures=n-good)
    return table,count


def mechanism(report,chains):
    """На неизменном знаменателе слева след доставки, справа экспертная оценка."""
    project={'mi':'more-itertools','p02':'SQLFluff','p05':'ESLint'}.get(report['project'],'Разработка')
    fig=Figure(project+'  /  когда все предки старше десяти шагов',
        'Без смешанных связей. Один знаменатель n на всю строку, включая задачи без записи. Слева — след доставки, справа — смысл.',
        'B: строка от 32 символов. C и D: ID. Для D «с текстом» — поле claim.text, не условия. Применение не доказывает влияния на успех.',[])
    fig.text(43,113,'ЛЕВАЯ ЧАСТЬ  /  СЛЕД ИНСТРУМЕНТОВ',13,'start','#215f81',700)
    fig.text(535,113,'ПРАВАЯ ЧАСТЬ  /  СЛЕПЫЕ ОЦЕНКИ СОДЕРЖАНИЯ',13,'start','#00796a',700)
    fig.text(1198,113,'?  нет вывода',15,'end','#65546b',600)
    headers=['На входе','В ответе','С текстом','Сохранено','Получено','Рассмотрено','Применено','Проверено']
    grid=[150,271,392,535,670,805,942,1077]
    metric=['stored','surfaced','consulted','applied','checked']
    by=defaultdict(list)
    for row in chains:
        if row['predecessors'] and all(row['step']-a>10 for a in row['predecessors']):
            by[row['role'],row['arm']].append(row)
    for role,labels,first,subtitle in [('main',['A','B','C','D'],152,'Основные задачи'),
                                     ('probe',['A','B','C','D','D0','D10'],499,'Новые пробы на снимках')]:
        fig.text(42,first,subtitle,19,'start',INK,700)
        fig.text(51,first+32,'Режим',13,'start','#506477',600)
        fig.text(128,first+32,'n',13,'end','#506477',600)
        for k,pos in enumerate(grid):fig.text(pos,first+32,headers[k],14,'start',INK,600)
        for j,tag in enumerate(labels):
            group=by[role,tag]
            n=len(group)
            y=first+66+j*59
            fig.body.append(f'<rect x="34" y="{y-22}" width="1172" height="55" rx="4" fill="#fff"/>')
            fig.text(51,y+10,tag,17,'start',PALETTE.get(tag,INK),700)
            fig.text(128,y+10,n,16,'end',INK,600)
            fig.segment(512,y-15,512,y+26,'#d7e3e7')
            flags=[[r['marker'] for r in group],[bool(r['identified']) for r in group],
                   [bool(r['text_of']) for r in group]]
            flags.extend([[r['expert_chain'][m] for r in group] for m in metric])
            for i,values in enumerate(flags):
                x=grid[i]
                if not n:
                    fig.text(x,y+6,'—',15,'start','#51697b')
                    continue
                true=values.count(1)
                missing=values.count(None)
                color='#215f81' if i<3 else '#00796a'
                fig.text(x,y+1,true,16,'start',color,600)
                if missing:fig.text(x+100,y+1,'? '+str(missing),14,'end','#65546b')
                fig.segment(x,y+14,x+100,y+14,'#e5edf1',7)
                if true:fig.segment(x,y+14,x+100*true/n,y+14,color,7)
                if missing:fig.segment(x+100*(n-missing)/n,y+14,x+100,y+14,'#b1a1b7',7)
    fig.text(43,948,'Число и цветная полоса — подтверждено. Сиреневый сегмент — неизвестно. Остаток — нет. Прочерк — нет таких задач.',15)
    return fig.render()


def eligibility(project,bands):
    """Каждый столбец соответствует отдельному префиксу, не поздней оценке одной задачи."""
    title={'p02':'SQLFluff','p05':'ESLint'}.get(project,'more-itertools')
    panel=Figure(title+'  /  когда D тратит меньше при не худшем результате',
           'Каждая полоска — от первого шага до 200-го. Условия: меньше ресурса, не меньше решений, не больше устаревших применений.',
           'Расход времени не равен денежной окупаемости. Эквивалент — оценка по тарифу, не сумма оплаты. Неопределённость не заменена нулём.',[])
    colors={'meets':'#007260','fails':'#b55827','unknown':'#768ba0','empty':'#e6ebef'}
    def rect(x,y,w,h,tag):
        panel.body.append(f'<rect x="{x:.2f}" y="{y}" width="{w:.2f}" height="{h}" fill="{colors[tag]}"/>')
    for offset,mode,msg in ((42,'meets','Выполнено'),(256,'fails','Не выполнено'),(513,'unknown','Неизвестно'),(743,'empty','Нет данных')):
        rect(offset,103,23,13,mode)
        panel.text(offset+33,115,msg,15,'start',INK,600)
    x0=166
    w=4.2
    for i,(tag,label) in enumerate((('elapsed','Суммарное время'),('tokens','Входные и выходные токены'),
                                    ('shadow','Эквивалент затрат по тарифу'))):
        first=146+i*272
        panel.body.append(f'<rect x="32" y="{first}" width="1174" height="253" rx="10" fill="#ffffff"/>')
        panel.text(52,first+35,label,20,'start',INK,650)
        panel.text(1154,first+35,'Выполнено / всего',14,'end','#506477')
        for j,control in enumerate('ABC'):
            y=first+62+54*j
            col=bands[f'D-{control}:{tag}']
            panel.text(52,y+20,'D − '+control,17,'start',INK,600)
            rect(x0,y,200*w,27,'empty')
            for band in col['periods']:
                rect(x0+(band['start']-1)*w,y,(band['end']-band['start']+1)*w,27,band['verdict'])
            panel.text(1154,y+20,str(col['totals'].get('meets',0))+' / '+str(col['n']),16,'end',INK,600)
        for t in (1,10,25,50,100,150,200):
            x=x0+w*(t-.5)
            panel.segment(x,first+207,x,first+214,'#687d91')
            panel.text(x,first+233,str(t),13,'middle','#51697b')
    return panel.render()


def matched(project,comparators):
    """Те же условные цены, что в limits. Показывать с объёмом исключений и качеством до и после отбора."""
    title={'p02':'SQLFluff','p05':'ESLint'}.get(project,'more-itertools')
    panel=Figure(title+'  /  что меняет отбор пар с полными счётчиками',
           'Накопленные результаты к рубежу. Сверху — влияние отбора на успехи. Внизу — условная цена успеха, не счёт и не полная стоимость.',
           'Цена: 100 × (1 − цена D / цена контроля). Плюс выгоден D. У каждого контроля свой набор полных пар. Кольца — совпадение. Пропуск — нет оценки.',
           [(42,'A','D против отсутствия памяти'),(411,'B','D против Markdown'),(758,'C','D против MemPalace')])
    axis=list(enumerate(K))

    def value(r,key):
        if not r:return None
        pair=r['complete_shadow_pairs']
        if key=='missing':return r['n']-pair['n']
        if key=='before':
            m=r['measures']['shadow']
            return m['D']['accepted']-m['X']['accepted']
        if key=='after':
            return pair['D']['accepted']-pair['X']['accepted'] if pair['n'] else None
        return pair['percent_difference_per_success'][key]

    for i,(metric,unit,key) in enumerate((
        ('Принято: D минус контроль, все пары','задач','before'),
        ('Принято: D минус контроль, после отбора','задач','after'),
        ('Исключено пар','штук','missing'),
        ('Выигрыш в цене по тарифу','%','shadow'),
        ('Выигрыш без скидки за кэш','%','no_cache'),
        ('С кэшем, сервером и установкой','%','plus_reinstall'))):
        series={x:[(j,value(comparators[x]['prefix'].get(str(t)),key)) for j,t in axis]
                for x in 'ABC' if x in comparators}
        panel.plot(i,metric,unit,axis,series,marks=True)
    return panel.render()


def overview(report,obs):
    table,n=main_series(obs)
    project=report['project']
    end=25 if project=='mi' else 200
    ticks=[(i,i) for i in ((1,5,10,15,20,25) if end==25 else (1,10,25,50,100,150,200))]
    title=('SQLFluff' if project=='p02' else 'ESLint' if project=='p05' else 'more-itertools')
    a=Figure(title+'  /  основные назначения',
             f'Сопоставленные шаги: {n} из {end}. Накопленные показатели, кроме текущего размера профиля. Пустая область — данных нет.',
             'Эквивалент по доступным квитанциям — нижняя граница, не счёт. Индексы входят в объём. События без разметки не считаются нулями.',
             [(42,'A','без памяти'),(301,'B','Markdown'),(553,'C','MemPalace'),(823,'D','Continuum Next')])
    for i,(label,unit,key,domain) in enumerate((
        ('Доля принятых первых сдач','%','success',(0,100,4)),
        ('Непринятые сдачи','штук','failures',None),
        ('Расход по квитанциям','USD, экв. ≥','shadow',None),
        ('Время сессий','мин','elapsed',None),
        ('Размер сохранённого профиля','КиБ','bytes',None),
        ('Устаревшие применения','подтверждено ≥','stale',None))):
        series={arm:[(k,v[key] if key!='bytes' else v[key]/1024) for k,v in points.items()]
                for arm,points in table.items()}
        a.plot(i,label,unit,ticks,series,domain)
    b=Figure(title+'  /  цена и качество относительно D',
             'Разница D минус контроль. Для числа принятых положительная разница в пользу D; для расходов выгодны отрицательные значения.',
             'Здесь только полные суммы. После первого пропуска цены или токенов линия прерывается. Нет сведений о полной денежной стоимости.',
             [(42,'A','D − без памяти'),(374,'B','D − Markdown'),(720,'C','D − MemPalace')])
    for i,(label,unit,key,scale) in enumerate((
        ('Дополнительно принято','задач','ok',1),
        ('Токены: вход + выход','млн','tokens',1e6),
        ('Условная цена','USD, экв.','shadow',MONEY_SCALE),
        ('Время сессий','мин','elapsed',60000),
        ('Применения устаревшей информации','случаев','stale',1),
        ('Подготовка, вызовы памяти, закрытие','с','traffic',1))):
        series={}
        path=report['economy']['trajectory']
        for control in 'ABC':
            if key=='traffic':
                series[control]=[(k,table['D'][k][key]-v[key]) for k,v in table[control].items()]
            else:
                series[control]=[(x['step'],None if None in (x[key],y[key]) else (x[key]-y[key])/scale)
                                 for x,y in zip(path.get('D',[])[:n],path.get(control,[])[:n])]
        b.plot(i,label,unit,ticks,series)
    c=Figure(title+'  /  новые пробы по снимкам',
             'На каждом рубеже показаны только полные восьмёрки. По горизонтали — рубеж, а не длительность. Шаг оценки на восьми парах — 12,5 п.п.',
             'S10: снимки D и D10 одинаковы. Разрыв в этой точке — вариативность ответов. Двойной кружок: H и M совпали. Пропуски не заполнены.',
             [(42,'H','D − последние десять'),(474,'M','D − пустой профиль')])
    axis=list(enumerate(K))
    def probe(t,label,key):
        row=report['intervals'][t]['controls']
        if not row:return None
        name='D-D10' if label=='H' else 'D-D0'
        pair=row['paired'][name]
        if key in ('win','loss','both','neither','paired_pp'):
            return pair[key]
        return pair['strict']['delta_pp']
    for i,(caption,key) in enumerate((('Разница успехов','paired_pp'),('При строгой оценке','strict'),
                       ('Успех только D','win'),('Успех только контроля','loss'),
                       ('Обе сдачи приняты','both'),('Обе сдачи отклонены','neither'))):
        series={z:[(j,probe(t,z,key)) for j,t in axis] for z in ('H','M')}
        c.plot(i,caption,'п.п.' if i<2 else 'из 8',axis,series,(-100,100,4) if i<2 else (0,8,4),True)
    return {'overview.svg':a.render(),'differences.svg':b.render(),'probes.svg':c.render()}
