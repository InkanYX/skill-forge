import io
import json
import re
from collections import defaultdict
from itertools import combinations

from fastapi import HTTPException,Response
from sqlalchemy import select

from app.historical_keywords import normalize
from app.sales_analysis import SalesFact,SalesReport,mapping


ATTRS={
    '材质':'metal|steel|wood|wooden|aluminum|polyester|resin|plastic|fabric|vinyl',
    '功能':'waterproof|wind resistant|uv protection|windproof|rainproof|mosquito netting|water resistant',
    '结构':'hardtop|soft top|pop up|double roof|retractable|foldable|portable|wall mounted',
    '配件':'netting|curtains?|sidewalls?|replacement|parts|accessories|screens?',
    '场景':'garden|patio|backyard|camping|deck|outdoor|beach|pool',
    '颜色':'black|gray|grey|white|beige|blue|red|brown|green|khaki',
    '尺寸':r'\d+(?:\.\d+)?x\d+(?:\.\d+)?(?:x\d+)?',
}
PATTERNS={key:re.compile(r'\b(?:'+values+r')\b') for key,values in ATTRS.items()}


def attributes(text):
    text=re.sub(r'(\d)\s*(?:ft|feet|\x27)?\s*[x×*]\s*(?=\d)',r'\1x',text.replace('-',' '))
    return {(key,value) for key,p in PATTERNS.items() for value in p.findall(text)}


def demand(db,opt):
    values=defaultdict(lambda:[0,0,0,0,set(),defaultdict(float),set()]);last=None
    query='''select name,asin,substr(a,1,4),substr(b,1,4),clicks,orders,cost,sales from sample
        where (case when ?='exact' then name=? or ?='' else instr(name,?)>0 end) order by name'''
    for name,asin,y,z,*row in db.execute(query,(opt.match_mode,*[normalize(opt.q)]*3)):
        if last!=name:
            tags=sorted(attributes(name));last=name
            keys=[f'{k} · {v}' for k,v in tags]
            if opt.tool=='combinations':
                keys=[' + '.join(value for _,value in group) for n in (2,3) for group in combinations(tags[:12],n) if len({k for k,_ in group})==n]
        for key in keys:
            stats=values[key]
            for i,v in enumerate(row):stats[i]+=v
            if asin:stats[4].add(asin)
            if y==z:stats[5][y]+=row[1]
            if len(stats[6])<3:stats[6].add(name)
    items=[dict(name=k,clicks=c,purchases=o,spend=s,sales=v,cvr=o/c if c else None,acos=s/v if v else None,
                roas=v/s if s else None,products=len(a),history=dict(sorted(years.items())),examples=sorted(samples))
           for k,(c,o,s,v,a,years,samples) in values.items()]
    items.sort(key=lambda r:(-r['purchases'],-r['clicks'],r['name']))
    return dict(total=len(items),items=items[(opt.page-1)*100:opt.page*100])


def compare(db,session,opt,owner):
    report=session.scalar(select(SalesReport).where(SalesReport.id==opt.report,SalesReport.owner_id==owner,
        SalesReport.kind=='ads',SalesReport.archived.is_(False),SalesReport.status=='committed',SalesReport.currency==opt.currency))
    if not report:raise HTTPException(404,'请先选择本账号同币种的有效广告报表。')
    sites={r[0] for r in db.execute('select site from sites')}
    if sites!={report.marketplace}:raise HTTPException(422,'请将历史筛选限定到当前报表的同一站点。')
    meta=json.loads(report.metadata_json);old={}
    sheet=next((s for s in json.loads(report.payload) if s['name']==meta.get('sheet')),None)
    if sheet:
        idx=mapping('ads',sheet['headers'])['term']
        if idx>=0:old={r['row']:r['values'][idx] for r in sheet['rows'] if len(r['values'])>idx}
    now=defaultdict(lambda:[0,0,0,0]);missing=0
    for content,metrics,line in session.execute(select(SalesFact.content,SalesFact.metrics,SalesFact.row_number).where(SalesFact.import_id==report.id)):
        data=json.loads(content);m=json.loads(metrics);term=normalize(data.get('term') or old.get(line) or '')
        if opt.asin and data.get('asin','').upper()!=opt.asin.upper():continue
        if not term:missing+=1;continue
        for i,k in enumerate(('clicks','ad_orders','spend','ad_sales')):now[term][i]+=float(m.get(k) or 0)
    if not now:raise HTTPException(422,'本报表没有可比搜索词。请导入含搜索词、日期、广告商品和广告指标的明细。')
    items=[]
    for term,c,o,s,v in db.execute('''select name,sum(clicks),sum(orders),sum(cost),sum(sales) from sample
            where b<? and (case when ?='exact' then name=? or ?='' else instr(name,?)>0 end) group by name having sum(clicks)>=?''',
            (report.start,opt.match_mode,*[normalize(opt.q)]*3,opt.sample)):
        current=now.get(term);cc,co,cs,cv=current or (0,0,0,0)
        notes=[]
        if not current and o>=max(3,opt.min_orders) and v and s<=v*opt.target:notes.append('未见同词记录，检查覆盖')
        if cc>=opt.sample and c:
            if o/c>=opt.baseline and co/cc<.75*o/c:notes.append('转化下滑')
            if co/cc>=opt.baseline and co/cc>1.25*o/c:notes.append('转化增长')
            if s and cs/cc>1.25*s/c:notes.append('CPC 上涨超 25%')
        if cs and s>opt.target*v and cs>opt.target*cv:notes.append('持续超目标花费')
        if notes:items.append(dict(name=term,action=' · '.join(notes),clicks=c,purchases=o,cpc=s/c if c else None,cvr=o/c if c else None,
            current_cvr=co/cc if cc else None,current_cpc=cs/cc if cc else None,current_spend=cs if current else None))
    items.sort(key=lambda r:-r['purchases'])
    return dict(items=items[(opt.page-1)*100:opt.page*100],total=len(items),missing=missing,start=report.start,end=report.end)


def workbook(rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    labels={'name':'搜索词','group':'推荐组','match':'建议匹配','reason':'依据','grade':'等级','score':'评分','quadrant':'象限','channel':'成交类型',
        'impressions':'展示','clicks':'点击','purchases':'购买','spend':'花费','sales':'销售额','ctr':'CTR','cpc':'CPC','cvr':'CVR','acos':'ACOS',
        'direct':'推广销售','halo':'光环销售','direct_acos':'推广ACOS','halo_share':'光环占比','selling':'有订单推广商品数','consecutive':'连续成交年数','risk':'待核行'}
    labels.update(tags='标签',family='归组',confidence='可信度')
    book=Workbook(write_only=True);sheet=None
    for i,r in enumerate(rows):
        if i%1000000==0:
            sheet=book.create_sheet();sheet.append(list(labels.values()))
        cells=[];r=dict(r)
        for key in labels:
            value=r.get(key);cell=WriteOnlyCell(sheet,value=value)
            if isinstance(value,str):cell.data_type='s'
            if key in ('ctr','cvr','acos','direct_acos','halo_share'):cell.number_format='0.00%'
            cells.append(cell)
        sheet.append(cells)
    if sheet is None:raise HTTPException(422,'没有可导出的关键词。')
    output=io.BytesIO();book.save(output)
    return Response(output.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':'attachment; filename="keywords.xlsx"'})
