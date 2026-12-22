"""Disk-backed search-term rollups. Never send source reports to a model."""
import json
import re
from datetime import date
import sqlite3
import threading
from collections import OrderedDict
from contextlib import closing
from tempfile import TemporaryDirectory
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.historical_ads_models import HistoricalAdFact as F, HistoricalImport as Batch
from app.historical_ads_ops import source, split_indexes, tokens, series
from app.historical_ads_parser import number,normal,site as site_code
from app.historical_insights import describe,parts,insights,wilson,SIZE


def normalize(text):
    return ' '.join(text.casefold().split())


def amount(cells, key):
    if key is None:return None
    try:
        value=number(cells.get(key))
        return float(value) if value is not None else None
    except ValueError:return None


def build_index(db,session,where,owner,raw=True):
    def columns(summary):
        headers=json.loads(summary).get('headers',[])
        return split_indexes(headers)+[next((str(i) for i,v in enumerate(headers) if normal(v) in names),None) for names in (
            {'推广的商品名称','商品标题','advertisedproducttitle','productname'},
            {'推广的商品品类','品类','category'}, {'已售商品数量推广','unitssoldpromoted','advertisedunits'})]
    indexes={k:columns(summary) for k,summary in session.execute(
        select(Batch.id,Batch.summary).where(Batch.owner_id==owner,Batch.kind=='ads',Batch.status=='active'))}
    stmt=source(where,F.term_key,F.asin,F.start,F.end,F.impressions,F.clicks,F.spend,F.purchases,
                F.sales,F.dedup_status,F.import_id,F.details,F.marketplace,F.term_kind)
    audit={k:[0]*6 for k in ('text','asin','missing')}
    missing=[0,0,0]
    products={};sites=set();excluded={}
    def records():
        for term,asin,a,b,imp,clicks,cost,orders,sales,status,batch,details,site,kind in session.execute(stmt.execution_options(yield_per=2000)):
            counts=audit[kind]
            for j in ([0,3] if status=='included' else [0]):
                counts[j]+=1;counts[j+1]+=float(orders);counts[j+2]+=float(cost)
            if term and status!='included':
                loss=excluded.setdefault((term,asin),[0,0,0]);loss[0]+=1;loss[1]+=float(orders);loss[2]+=float(cost)
            if not raw and status!='included':continue
            sites.add(site_code(site))
            cols=indexes.get(batch,(None,)*5)
            cells=json.loads(details) if any(cols) else {}
            direct=amount(cells,cols[0]);units=amount(cells,cols[4])
            if asin:
                product=products.setdefault(asin,['','',0,0])
                for n in range(2):product[n]=product[n] or cells.get(cols[2+n],'')
                if units and direct is not None:product[2]+=direct;product[3]+=units
            if not term:
                missing[0]+=1;missing[1]+=float(orders);missing[2]+=float(sales)
                continue
            yield (term,asin,a,b,imp,clicks,float(cost),float(orders),float(sales),int(status!='included'),
                   direct,amount(cells,cols[1]))
    db.execute('pragma journal_mode=off')
    db.execute('create table facts(name,asin,a,b,imp,clicks,cost,orders,sales,risk,direct,halo)')
    db.executemany('insert into facts values(?,?,?,?,?,?,?,?,?,?,?,?)',records())
    db.execute('create table audit(kind,rows,purchases,spend,safe_rows,safe_orders,safe_spend)')
    db.executemany('insert into audit values(?,?,?,?,?,?,?)',[(k,*v) for k,v in audit.items()])
    db.execute('create table exclusions(name,asin,excluded_rows,excluded_orders,excluded_spend)')
    db.executemany('insert into exclusions values(?,?,?,?,?)',((*key,*v) for key,v in excluded.items()))
    db.execute('create table missing(rows_count,purchases,sales)')
    db.execute('insert into missing values(?,?,?)',missing)
    db.execute('create table products(asin text primary key,title,category,price)')
    db.executemany('insert into products values(?,?,?,?)',((asin,t,c,s/u if u else None) for asin,(t,c,s,u) in products.items()))
    db.execute('create table sites(site)')
    db.executemany('insert into sites values(?)',((v,) for v in sites))
    db.execute('create index by_name on facts(name)')
    rollup(db,'facts','words')
    db.execute('create table labels(name text primary key,family,tags)')
    db.executemany('insert into labels values(?,?,?)',((w,*describe(w)) for w, in db.execute('select name from words')))
    db.execute('create unique index word_key on words(name)')
    db.commit()


def rollup(db,table,output):
    db.create_function('streak',1,streak)
    db.execute(f'''create {'temp' if output!='words' else ''} table {output} as select name, sum(imp) impressions,sum(clicks) clicks,
        round(sum(cost),6) spend,sum(orders) purchases,round(sum(sales),6) sales,sum(risk) risk,
        count(*) records,max(b) last_seen, sum(case when a>=date((select max(b) from {table}),'-89 days') then orders else 0 end) recent,
        streak(group_concat(distinct case when orders>0 and substr(a,1,4)=substr(b,1,4) then substr(a,1,4) end)) consecutive,
        count(distinct nullif(asin,'')) products,
        count(distinct case when orders>0 then nullif(asin,'') end) selling,
        count(distinct case when orders>0 and substr(a,1,4)=substr(b,1,4) then substr(a,1,4) end) years,
        case when count(direct)=count(*) then round(sum(direct),6) end direct,
        case when count(halo)=count(*) then round(sum(halo),6) end halo
        from {table} group by name''')


def streak(value):
    best=run=last=0
    for year in sorted(set(map(int,value.split(',')))) if value else []:
        run=run+1 if year==last+1 else 1;last=year;best=max(best,run)
    return best


class KeywordIndex:
    """A reference to the temporary directory keeps it alive during concurrent reads."""
    def __init__(self):
        self.entries=OrderedDict()
        self.lock=threading.Lock()
        self.building={}

    def get(self,engine,key,where,owner,raw=True):
        while True:
            with self.lock:
                if key in self.entries:
                    self.entries.move_to_end(key)
                    return self.entries[key]
                pending=self.building.get(key)
                if pending is None:
                    self.building[key]=threading.Event()
                    break
            pending.wait()
        try:
            folder=TemporaryDirectory(prefix='sf-terms-',ignore_cleanup_errors=True)
            with Session(engine) as session,closing(sqlite3.connect(Path(folder.name)/'index.db')) as db:
                build_index(db,session,where,owner,raw)
            with self.lock:
                self.entries[key]=folder
                while len(self.entries)>4:self.entries.popitem(last=False)
            return folder
        finally:
            with self.lock:self.building.pop(key).set()


SEGMENTS={
    'all':'1','efficient':'sales>0 and acos<=:target','multi':'selling>=2',
    'long':"purchases>0 and name like '% % %'",'stable':'years>=2',
    'direct':'direct>0 and direct_acos<=:target','halo':'halo_share>=0.5',
    'risk':'risk>0','core':"quadrant='核心成交'",'potential':"quadrant='潜力验证'",
    'zero':'purchases=0 and spend>0','balanced':"channel='综合型'",'loss':"channel='低效型'",
    'single':"channel='直接成交型'",'traffic':"channel='引流型'",
    'weak':"quadrant='低转化复核'",'watch':"quadrant='继续观察'",
}


def analyze_words(db,opt,selected,export=False):
    db.row_factory=sqlite3.Row
    params=opt.model_dump();params['search']=normalize(opt.q)
    clauses=['clicks>=:min_clicks','spend>=:min_spend','purchases>=:min_orders','consecutive>=:streak']
    if opt.tag:clauses.append("instr('|'||tags||'|','|'||:tag||'|')>0")
    if opt.confidence:clauses.append('confidence=:confidence')
    if opt.min_years:clauses.append('years>=:min_years')
    if opt.min_halo:clauses.append('halo_share>=:min_halo')
    if opt.group_key:clauses.append('family=:group_key')
    if opt.drill:
        required=set(opt.drill)
        db.create_function('drilled',1,lambda w:int(required<=parts(w)))
        clauses.append('drilled(name)')
    if opt.max_acos:clauses.append('acos<=:max_acos')
    if opt.only_zero:clauses.append('purchases=0')
    if opt.max_cost:clauses.append('cpc<=:max_cost')
    if opt.q.strip():clauses.append('name=:search' if opt.match_mode=='exact' else 'instr(name,:search)>0')
    if opt.min_cvr:clauses.append('cvr>=:min_cvr')
    if opt.max_cpc:clauses.append('cpc<=:max_cpc')
    if opt.root:
        db.create_function('matches_root',1,lambda s:int(opt.root in tokens(s,opt.unit)))
        clauses.append('matches_root(name)')
    if selected is not None:
        db.execute('create temp table saved(name text primary key)')
        db.executemany('insert or ignore into saved values(?)',((word,) for word in selected))
        clauses.append('name in (select name from saved)')
    if opt.grade:clauses.append('grade=:grade')
    if opt.segment not in SEGMENTS:raise HTTPException(422,'未知关键词分组')
    table='subset' if opt.product_hint or opt.price else 'words'
    sites=[row[0] for row in db.execute('select site from sites')]
    params['same_site']=int(len(sites)==1 and sites[0] not in ('','UNSPECIFIED'))
    restrict=' where asin in (select asin from peers)' if table=='subset' else ''
    db.execute('create temp table diffs as select name,sum(excluded_rows) removed,sum(excluded_orders) order_gap,sum(excluded_spend) spend_gap from exclusions'+restrict+' group by name')
    db.execute('create unique index temp.diff_key on diffs(name)')
    n,c,o,s,v=db.execute(f'''select count(*),sum(clicks),sum(purchases),sum(spend),sum(sales) from {table}
        left join diffs using(name) where clicks>=? and removed is null and purchases<=clicks and name not glob 'b0????????' ''',(opt.sample,)).fetchone()
    auto=bool(opt.automatic and params['same_site'] and n>=10 and c>=300 and o and o<=c and s and v)
    if auto:params.update(baseline=o/c,target=s/v)
    benchmark=dict(auto=auto,n=n,baseline=params['baseline'],target=params['target'])
    db.execute(f'''create temp table candidates as with ratios as (
        select *,1.0*clicks/impressions ctr,spend/clicks cpc,1.0*purchases/clicks cvr,
            spend/sales acos,spend/direct direct_acos,halo/sales halo_share,sales/spend roas
        from {table} join labels using(name) left join diffs using(name)), ranked as (
        select *,case when removed>0 or not :same_site or purchases>clicks then '待核'
          when clicks<:sample then 'D' when last_seen<date((select max(last_seen) from {table}),'-365 days') or years<2 then 'C'
          when selling>=2 and clicks>=3*:sample and years>=3 then 'A' else 'B' end confidence,
          case when direct is null or halo is null or abs(direct+halo-sales)>0.02 then '资料不足'
            when sales<=0 or acos>:target then '低效型' when halo_share>=0.6 then '引流型'
            when halo_share<=0.2 then '直接成交型' else '综合型' end channel,
            case when clicks>=:sample and cvr>=:baseline then '核心成交'
            when clicks>=:sample then '低转化复核'
            when cvr>=:baseline and purchases>0 then '潜力验证' else '继续观察' end quadrant,
            case when clicks>=max(10,:sample) and :same_site then cast(round(
                20*min(1,purchases/10.0)+20*min(1,cvr/:baseline)+
                20*case when sales<=0 then 0 when spend<=0 then 1 else min(1,:target*sales/spend) end+
                15*min(1,consecutive/3.0)+10*min(1,selling/3.0)+10*min(1,recent/3.0)+5*(1.0-1.0*risk/records)) as integer) end score
        from ratios), graded as (
        select *,case when score is null then '待观察' when score>=90 then 'S' when score>=75 then 'A'
            when score>=60 then 'B' when score>=40 then 'C' else 'D' end grade from ranked)
        select * from graded where '''+' and '.join(clauses),params)
    where=SEGMENTS[opt.segment]
    order=opt.order
    stmt='select * from candidates where '+where+f' order by {order} is null, {order} '+('asc' if opt.ascending else 'desc')+',name'
    if export:return db.execute(stmt,params)
    counts=dict(db.execute('select quadrant,count(*) from candidates group by quadrant').fetchall())
    summary=dict(db.execute('''select count(*) total,sum(purchases) purchases,sum(spend) spend,
        sum(sales) sales,sum(clicks) clicks,count(case when risk>0 then 1 end) flagged,
        count(case when purchases>0 then 1 end) converted from candidates where '''+where,params).fetchone())
    items=[dict(row) for row in db.execute(stmt+' limit 100 offset :offset',dict(params,offset=(opt.page-1)*100))]
    for item in items:item['interval']=wilson(item['clicks'],item['purchases'])
    dots=[dict(r) for r in db.execute('select name,clicks,cvr,acos,spend,quadrant from candidates where clicks>0 and '+where+' order by spend desc,name limit 200',params)]
    halo_products=[]
    if opt.halo_products:
        db.execute('create unique index temp.selected_by_name on candidates(name)')
        halo_products=[dict(r) for r in db.execute('''with chosen as (select name from candidates where '''+where+''')
            select asin,count(*) records,sum(halo>0) hits,sum(halo) halo,sum(sales) sales,
            sum(halo)/sum(sales) share from sample join chosen using(name) where asin<>''
            group by asin having count(halo)=count(*) and count(direct)=count(*) and sum(halo)>0
              and abs(sum(direct)+sum(halo)-sum(sales))<=0.02
            order by hits desc,halo desc,asin limit 20''',params)]
    return dict(summary=summary,items=items,counts=counts,dots=dots,sites=sites,halo_products=halo_products,
                benchmark=benchmark,**insights(db,opt,where,params),missing=dict(db.execute('select * from missing').fetchone()))


def subset(db,opt,product=''):
    db.row_factory=sqlite3.Row
    if opt.price or opt.product_hint or product:
        keys=features(product+' '+opt.product_hint)
        hits=[]
        for asin,title,category,price in db.execute('select * from products'):
            if opt.price and (not price or not .75*opt.price<=price<=1.25*opt.price):continue
            text=normalize(title+' '+category+' '+asin)
            if opt.product_hint and normalize(opt.product_hint) not in text:continue
            if product and (not relevant(keys,features(text)) or incompatible(keys,features(text))):continue
            hits.append((asin,))
        if not hits and product and not opt.price and not opt.product_hint:
            db.execute('create temp view sample as select * from facts')
            return 0
        db.execute('create temp table peers(asin text primary key)')
        db.executemany('insert into peers values(?)',hits)
        db.execute('create temp table sample as select * from facts where asin in (select asin from peers)')
        db.execute('create index temp.sample_name on sample(name)')
        rollup(db,'sample','subset')
        return len(hits)
    db.execute('create temp view sample as select * from facts')
    return None


def word_detail(db,term,opt):
    db.row_factory=sqlite3.Row
    term=normalize(term)
    rows=db.execute('select cost/clicks price,clicks from sample where name=? and clicks>0 order by price',(term,))
    total=db.execute('select sum(clicks) from sample where name=?',(term,)).fetchone()[0]
    quantiles=[];running=0
    for price,clicks in rows:
        running+=clicks
        while len(quantiles)<4 and running>=total*(.25,.5,.75,.9)[len(quantiles)]:quantiles.append(price)
    items=db.execute('''select asin,sum(clicks) clicks,sum(orders) purchases,sum(cost) spend,sum(sales) sales,
        case when count(direct)=count(*) then sum(direct) end direct,
        case when count(halo)=count(*) then sum(halo) end halo from sample where name=?
        group by asin order by purchases desc,spend desc,asin limit 10''',(term,))
    return dict(cpc=quantiles,products=[dict(r) for r in items],**calendar(db,opt,term))


def calendar(db,opt,term=''):
    query='select a,b,sum(imp),sum(clicks),sum(cost),sum(orders),sum(sales),count(*),sum(risk) from sample'
    args=[]
    if term:query+=' where name=?';args=[term]
    elif opt.q:
        query+=' where name=?' if opt.match_mode=='exact' else ' where instr(name,?)>0'
        args=[normalize(opt.q)]
    rows=[(date.fromisoformat(a).toordinal(),date.fromisoformat(b).toordinal(),v) for a,b,*v in db.execute(query+' group by a,b order by a,b',args)]
    if not rows:return dict(periods={},annual=[],first=None,first_order=None)
    def periods(cycle,values=rows):
        return [dict(start=p['start'],end=p['end'],partial=p['partial'],days=p['days'],change=p['raw_change'],**p['raw'])
                for p in series(values,opt.model_copy(update={'cycle':cycle}))['points']]
    first=date.fromordinal(rows[0][0]);last=date.fromordinal(max(v[1] for v in rows))
    orders=[(a,b) for a,b,v in rows if v[3]>0]
    annual=periods('year')
    for year in annual:
        # Compare identical calendar dates, clipping leap day to February 28.
        def before(text):
            d=date.fromisoformat(text)
            try:return d.replace(year=d.year-1)
            except ValueError:return d.replace(year=d.year-1,day=28)
        if int(year['start'][:4])<=first.year:continue
        a,b=before(year['start']),before(year['end'])
        if a<first:continue
        prev=[r for r in rows if r[0]<=b.toordinal() and r[1]>=a.toordinal()]
        if not prev:continue
        result=series(prev,opt.model_copy(update={'cycle':'custom','start':a.isoformat(),'end':b.isoformat()}))
        year['previous']=result['overall']['raw'];year['previous_dates']=[a.isoformat(),b.isoformat()]
    return dict(first=first.isoformat(),last=last.isoformat(),annual=annual,
                first_order=[date.fromordinal(min(x)).isoformat() for x in zip(*orders)] if orders else None,
                periods={k:periods(k) for k in ('month','opsQuarter','opsHalf')})


VOCAB={'gazebo':'凉亭','carport':'车棚','tent':'帐篷','shed':'储物棚','canopy':'遮阳棚','bike':'自行车',
       'metal':'金属','steel':'钢','wood':'木','aluminum':'铝','netting':'防蚊','waterproof':'防水',
       'hardtop':'硬顶','garden':'花园','patio':'庭院','black':'黑色','white':'白色'}
KINDS={'gazebo','carport','tent','shed','canopy','bike','pergola','umbrella','awning','greenhouse','pool','chair','table'}


def features(text):
    text=SIZE.sub(r'\1x\2',text.casefold()).replace('pop-up','popup').replace('pop up','popup').replace('hard top','hardtop').replace('soft top','softtop')
    text=re.sub(r'(\d)\s*(?:ft|feet|\x27)?\s*[×x*]\s*(?=\d)',r'\1x',text.casefold())
    words=set(re.findall(r'[a-z]+|\d+x\d+',text)) | {k for k,v in VOCAB.items() if v in text}
    return {w.rstrip('s') if w.endswith('s') and len(w)>4 else w for w in words if len(w)>2} - {
        'and','the','with','for','from','outdoor','product','title','information','card','true','false','description','sku','confirmed','name','size','color','feet'}


def relevant(keys,words):
    required=keys&KINDS
    return bool(required&words) if required else len(keys&words)>=2


def incompatible(keys,words):
    for options in ({'popup','softtop','hardtop'},{'wood','wooden','steel','aluminum','metal'}):
        a,b=keys&options,words&options
        if a and b and not a&b and not ({'wood','wooden'}>=a|b or ('metal' in a|b and not (a|b)&{'wood','wooden'})):return True
    return bool((words-keys)&{'replacement','spare','part','parts','repair','accessories','accessory'})


def launch(db,opt,product,peers):
    keys=features(product+' '+opt.product_hint)
    if not peers and (opt.price or opt.product_hint):return dict(groups={},peers=0,notice='没有符合商品条件或价格带的可比商品。')
    groups={'核心成交':[],'潜力测试':[],'风险复核':[]}
    # Use the same scoring rules as the library, independently of its paging and word filters.
    scoring=type(opt)(sample=opt.sample,baseline=opt.baseline,target=opt.target,automatic=opt.automatic,product_hint='peers' if peers else '',min_clicks=1,order='purchases')
    for r in analyze_words(db,scoring,None,True):
        word=r['name'];tags=features(word);shared=keys&tags
        if not shared or not relevant(keys,tags) or re.fullmatch(r'b0[a-z0-9]{8}',word):continue
        dimensions=lambda v:{s for s in v if re.fullmatch(r'\d+x\d+',s)}
        conflict=bool(dimensions(keys) and dimensions(tags) and not dimensions(tags)&keys)
        inefficient=r['clicks']>=opt.sample and r['spend']>opt.target*r['sales']
        risk=conflict or incompatible(keys,tags) or inefficient or (r['clicks']>=opt.sample and not r['purchases'])
        direct=r['direct'];efficient=direct is not None and direct>0 and r['spend']<=direct*opt.target
        kind='风险复核' if risk else ('核心成交' if efficient and r['grade']!='待观察' and r['purchases']>=3 and not r['removed'] else '潜力测试')
        if len(groups[kind])<100:
            groups[kind].append(dict(r,matched=sorted(shared),relevance='低' if conflict else '高' if len(shared)>1 else '中',
                match='精准' if kind=='核心成交' else '人工复核' if risk else '词组' if len(shared)>1 else '广泛',
                reason='尺寸冲突' if conflict else '结构、材质或配件意图冲突' if incompatible(keys,tags) else '样本内无订单' if risk and not r['purchases'] else '综合 ACOS 超目标' if inefficient else '推广 ACOS 达标' if efficient else '小额验证'))
            if all(len(group)>=100 for group in groups.values()):break
    return dict(groups=groups,peers=peers,notice='按历史商品标题、品类和词面匹配' if peers else '无可比标题，仅使用搜索词匹配')


def backtest(db,opt):
    db.execute('''create temp table yearly as select name,substr(a,1,4) y,sum(clicks) c,sum(orders) o,sum(cost) s,sum(sales) v
        from sample where substr(a,1,4)=substr(b,1,4) and (case when ?='exact' then name=? or ?='' else instr(name,?)>0 end)
        group by name,substr(a,1,4)''',(opt.match_mode,*[normalize(opt.q)]*3))
    db.execute('create index temp.ykey on yearly(y,name)')
    bounds=dict((y,(a,b)) for y,a,b in db.execute('select substr(a,1,4),min(a),max(b) from sample where substr(a,1,4)=substr(b,1,4) group by 1'))
    def incomplete(y):return bounds.get(y)!=(y+'-01-01',y+'-12-31')
    return [dict(r,partial=incomplete(r['year']) or incomplete(str(int(r['year'])+1))) for r in db.execute('''select t.y year,count(*) n,sum(u.c is null) absent,sum(case when u.c<:sample then 1 else 0 end) thin,
        sum(case when u.c>=:sample and u.o>=:min_orders and u.v>0 and u.s<=:target*u.v then 1 else 0 end) passed
        from yearly t left join yearly u on u.name=t.name and u.y=cast(t.y+1 as text)
        where t.c>=:min_clicks and t.o>=:min_orders and t.v>0 and t.s<=:target*t.v and cast(t.y+1 as text) in (select distinct substr(a,1,4) from sample where substr(a,1,4)=substr(b,1,4))
        group by t.y order by t.y''',opt.model_dump())]
