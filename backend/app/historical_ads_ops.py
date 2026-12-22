"""Interval arithmetic on observed advertising records, without daily imputation."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date
import json
import re

from fastapi import HTTPException
from sqlalchemy import case, func, select
from app.historical_ads_models import HistoricalAdFact as F, HistoricalImport as Batch
from app.historical_ads_parser import normal, number

FIELDS = ('impressions','clicks','spend','purchases','sales','rows','risk')
PERIODS = {'month':(1,1),'quarter':(3,1),'half':(6,1),'year':(12,1),
           'opsQuarter':(3,2),'opsHalf':(6,2),'opsYear':(12,8)}


def source(where, *cols):
    return select(*cols).select_from(F).join(Batch,F.import_id==Batch.id).where(*where)


def interval_rows(session, where):
    sums = [func.sum(getattr(F,k)) for k in FIELDS[:5]]
    stmt = source(where,F.start,F.end,F.dedup_status,*sums,func.count()).group_by(
        F.start,F.end,F.dedup_status)
    rows = []
    for a,b,safe,*values in session.execute(stmt):
        rows.append((date.fromisoformat(a).toordinal(),date.fromisoformat(b).toordinal(),
                     tuple(values+[0 if safe=='included' else values[-1]])))
    return sorted(rows)


def series(rows,settings):
    if not rows:return {'points':[], 'overall':None}
    starts = [r[0] for r in rows]
    first = max(starts[0],date.fromisoformat(settings.start).toordinal()) if settings.start else starts[0]
    last = max(r[1] for r in rows)
    if settings.end:last=min(last,date.fromisoformat(settings.end).toordinal())
    if last-first>366*40:raise HTTPException(422,'请限定在 40 年内分析。')
    # Prefix totals at both endpoints give intersecting sums, even for multi-year records.
    def prefix(index):
        keys,values=[],[[0]*14]
        for a,b,v in sorted(rows,key=lambda r:r[index]):
            key=(a,b)[index]
            if not keys or keys[-1]!=key:
                keys.append(key);values.append(values[-1].copy())
            for i,x in enumerate(v):
                values[-1][i]+=x
                if not v[6]:values[-1][i+7]+=x
        return keys,values
    sk,sv=prefix(0);ek,ev=prefix(1)
    def bounds(s,e):
        upper=[x-y for x,y in zip(sv[bisect_right(sk,e)],ev[bisect_left(ek,s)])]
        lower=[0]*14
        for j in range(bisect_left(starts,s),bisect_right(starts,e)):
            _,b,v=rows[j]
            if b<=e:
                for i,x in enumerate(v):
                    lower[i]+=x
                    if not v[6]:lower[i+7]+=x
        def pair(offset):
            return {k:[float(lower[offset+i]),float(upper[offset+i])] for i,k in enumerate(FIELDS)}
        raw,safe=pair(0),pair(7)
        return dict(start=date.fromordinal(s).isoformat(),end=date.fromordinal(e).isoformat(),days=e-s+1,
                    raw=raw,safe=safe)
    mode='raw' if settings.raw else 'safe'
    points=[];s=first
    while s<=last:
        partial=False
        if settings.cycle=='dynamic':
            best=-1
            for length in (7,14,21,30,45,60,90,120,180):
                end=min(last,s+length-1);candidate=bounds(s,end);v=candidate[mode]
                ratios=[lo/hi for lo,hi in (v[k] for k in ('sales','purchases','spend')) if hi]
                coverage=sum(ratios)/len(ratios) if ratios else v['rows'][0]/max(1,v['rows'][1])
                score=coverage*.8+.2*min(1,v['rows'][0]/10)-.12*coverage*(end-s)/180
                if coverage<.25:score+=.15*(end-s)/180
                if score>best:
                    point=candidate;best=score;partial=end<s+length-1
                if end==last or (coverage>=.9 and v['rows'][0]>=10):break
        elif settings.cycle=='custom':point=bounds(s,last)
        else:
            span,anchor=PERIODS[settings.cycle];d=date.fromordinal(s)
            offset=(d.month-anchor)%span
            idx=d.year*12+d.month-1-offset+span
            end=date(idx//12,idx%12+1,1).toordinal()-1 if idx<120000 else date.max.toordinal()
            partial=bool(offset or d.day!=1 or end>last)
            point=bounds(s,min(last,end))
        point['partial']=partial
        for name in ('raw','safe'):
            curr=point[name];change='无可比数据'
            if points and curr['rows'][1] and points[-1][name]['rows'][1]:
                prev=points[-1];lo,hi=curr['purchases'];pl,ph=prev[name]['purchases']
                change=('明确增长' if lo*prev['days']>ph*point['days'] else
                        '明确下降' if hi*prev['days']<pl*point['days'] else '方向未定')
            point[name+'_change']=change
        points.append(point);s+=point['days']
    return {'points':points,'overall':bounds(first,last)}


ATTRIBUTES = {
    '防蚊网':r'netting|mosquito nets?|bug screens?', '防雨':r'waterproof|rainproof|water resistant',
    '遮阳':r'sun shade|uv protection|sunblock', '抗风':r'windproof|wind resistant',
    '结构':r'pop up|foldable|hardtop|retractable', '材质':r'steel|wood|metal|aluminum|polyester',
    '场景':r'patio|garden|backyard|camping|outdoor|deck', '颜色':r'black|white|gray|beige|brown|blue|green',
    '配件':r'replacement|accessories|parts|curtains?|sidewalls?',
}
PATTERNS={k:re.compile(r'\b(?:'+v+r')\b') for k,v in ATTRIBUTES.items()}


def tokens(term,kind):
    text=re.sub(r'(\d)\s*[x×]\s*(?=\d)',r'\1x',term.casefold().replace('-',' '))
    words=re.findall(r'[^\W_]+',text)
    if kind=='word':return set(words)-{'a','in','to','of','the','and','for','with'}
    if kind=='phrase':return {a+' '+b for a,b in zip(words,words[1:])}
    return {k for k,p in PATTERNS.items() if p.search(text)} | set(re.findall(r'\b\d+x\d+\b',text))


def split_indexes(headers):
    names=[normal(h) for h in headers]
    return [next((str(i) for i,h in enumerate(names) if h in choices),None) for choices in (
        {'推广商品的销量','推广商品销售额','推广商品的销售额','salespromoted','advertisedproductsales'},
        {'销售额光环','光环销售额','saleshalo','halosales'})]


def enrich(session,where,field,items,owner):
    if not items:return
    indexes={key:split_indexes(json.loads(summary).get('headers',[])) for key,summary in session.execute(
        select(Batch.id,Batch.summary).where(Batch.owner_id==owner,Batch.kind=='ads',Batch.status=='active'))}
    totals={k:[0,0] for k in items}
    if any(any(pair) for pair in indexes.values()):
        stmt=source(where,field,F.import_id,F.details).where(field.in_(list(items)))
        for key,batch,details in session.execute(stmt.execution_options(yield_per=1000)):
            cells=json.loads(details)
            for i,col in enumerate(indexes[batch]):
                try:value=number(cells.get(col)) if col else None
                except ValueError:value=None
                if value is None:totals[key][i]=None
                elif totals[key][i] is not None:totals[key][i]+=value
    else:totals={key:[None,None] for key in items}
    for key,item in items.items():
        direct,halo=totals[key]
        item.update(direct=direct,halo=halo,direct_acos=item['spend']/float(direct) if direct else None)


def opportunities(session,where,opt,owner):
    from app.historical_ads import ratios
    if not opt.raw:where=[*where,F.dedup_status=='included']
    if opt.view=='roots' or opt.root:where=[*where,F.term_kind=='text']
    field=F.asin if opt.view=='products' else F.term_key
    cols=[func.sum(getattr(F,k)).label(k) for k in FIELDS[:5]]
    risk=func.sum(case((F.dedup_status!='included',1),else_=0)).label('risk')
    stmt=source(where,field.label('name'),*cols,risk,
                func.count(func.distinct(func.nullif(F.asin,''))).label('products'),
                func.count(func.distinct(case((F.purchases>0,func.nullif(F.asin,''))))).label('selling'),
                func.count(func.distinct(F.term_key)).label('terms')).group_by(field)
    def results():
        nonlocal total
        if opt.view!='roots':
            group=stmt.subquery();c=group.c
            tests=[c.clicks>=opt.min_clicks,c.spend>=opt.min_spend,c.purchases>=opt.min_orders]
            if opt.min_cvr:tests.extend([c.clicks>0,c.purchases>=opt.min_cvr*c.clicks])
            if opt.max_cpc:tests.extend([c.clicks>0,c.spend<=opt.max_cpc*c.clicks])
            if opt.segment=='efficient':tests.extend([c.sales>0,c.spend<=c.sales*opt.target])
            if opt.segment=='multi':tests.append(c.selling>=2)
            if opt.segment=='long':tests.extend([c.purchases>0,c.name.like('% % %')])
            if opt.view=='waste':tests.extend([c.spend>c.sales*opt.target,c.name!=''])
            if opt.view=='negative':tests.extend([c.purchases==0,c.sales==0,c.name!='',c.clicks>0])
            query=select(group).where(*tests).order_by(c[opt.sort].desc(),c.name)
            if not opt.root:
                query=query.add_columns(func.count().over().label('full_count')).offset(offset).limit(100)
            for row in session.execute(query.execution_options(yield_per=1000)).mappings():
                if not opt.root:total=row.full_count
                if not opt.root or opt.root in tokens(row.name,opt.unit):yield dict(row)
            return
        # Aggregate once per term and product. Each token contributes once per record.
        buckets=defaultdict(lambda:[0,0,0,0,0,0,0,set()]);previous=None
        query=source(where,F.term_key,F.asin,*cols,risk).group_by(F.term_key,F.asin).order_by(F.term_key)
        for term,asin,*values in session.execute(query.execution_options(yield_per=1000)):
            if term!=previous:keys=tokens(term,opt.unit)
            for token in keys:
                bucket=buckets[token]
                for i,x in enumerate(values):bucket[i]+=x
                bucket[6]+=int(term!=previous)
                if asin:bucket[7].add(asin)
            previous=term
        for key,v in sorted(buckets.items(),key=lambda item:(-item[1][FIELDS.index(opt.sort)],item[0])):
            if v[1]>=opt.min_clicks and v[2]>=opt.min_spend and v[3]>=opt.min_orders:
                yield dict(zip(FIELDS[:5],v),name=key,risk=v[5],terms=v[6],products=len(v[7]))
    count=0;items={};offset=(opt.page-1)*100;total=None
    for row in results():
        if total is not None or offset<=count<offset+100:
            row.update(ratios({k:row[k] for k in FIELDS[:5]}))
            row['gap']=max(0,row['spend']-opt.target*row['sales'])
            row['zero_probability']=(1-opt.baseline)**row['clicks'] if not row['purchases'] else None
            items[row['name']]=row
        count+=1
    if opt.view!='roots':enrich(session,where,field,items,owner)
    return dict(total=total if total is not None else count,items=list(items.values()))
