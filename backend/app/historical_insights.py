"""Keyword diagnostics are computed on the entire selection, before pagination."""
import re
from math import sqrt


SIZE=re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:feet|ft|')?\s*(?:x|×|by|\*)\s*(\d+(?:\.\d+)?)(?:\s*(?:ft|feet)\b|')?(?!\w)")
EXTRA={'品类':r'gazebos?|carports?|sheds?|canopy|tents?|pergolas?|greenhouses?|umbrellas?|awnings?',
       '品牌':r'outsunny|yardistry|purple leaf|eagle peak|abccanopy|sojag|kozyard|sunjoy|vevor|aoxun|happy travel',
       '价格':r'cheap|budget|under \d+|affordable|clearance|sale|discount',
       '使用需求':r'storage|shade|party|wedding|shelter|privacy|parking|portable|camping'}
MATCHES={k:re.compile(r'\b(?:'+v+r')\b') for k,v in EXTRA.items()}


def describe(name):
    from app.historical_keyword_tools import attributes
    text=SIZE.sub(r'\1x\2',name).replace('hard top','hardtop').replace('pop-up','pop up')
    tags={k for k,v in attributes(text)}|{k for k,p in MATCHES.items() if p.search(text)}
    if len(text.split())>=4:tags.add('长尾')
    if re.fullmatch('[a-z0-9]{10}',name) and name.startswith('b0'):tags.add('ASIN')
    # Only move a single terminal dimension. Preserve modifiers and their order.
    key=re.sub(r'^(.+) (\d+(?:\.\d+)?x\d+(?:\.\d+)?)$',r'\2 \1',text)
    return key,'|'.join(sorted(tags)) or '未分类'


def wilson(n,k):
    if not n or not 0<=k<=n or int(k)!=k:return None
    p=k/n;z=1.96
    center=p+z*z/(2*n);delta=z*sqrt((p*(1-p)+z*z/(4*n))/n)
    return [max(0,(center-delta)/(1+z*z/n)),min(1,(center+delta)/(1+z*z/n))]


def insights(db,opt,where,params):
    mode=opt.insight
    if not mode:return {}
    if mode=='数据质量':return {'audit':[dict(r) for r in db.execute('select * from audit')]}
    db.execute('create temp table chosen as select * from candidates where '+where,params)
    db.execute('create unique index temp.chosen_name on chosen(name)')
    if mode=='贡献分析':
        totals=db.execute('select sum(purchases),sum(direct),sum(sales),sum(spend),count(*)-count(direct) from chosen').fetchone()
        sums=[0]*4;points=[];hit=None;blocks=[];prev=[0]*4
        for i,r in enumerate(db.execute('select purchases,direct,sales,spend from chosen order by purchases desc,name'),1):
            for j,v in enumerate(r):sums[j]+=v or 0
            if totals[0] and not hit and sums[0]>=.8*totals[0]:hit=i
            if i in (10,50,100,500) or i<=100 or i%100==0:
                points.append([i,sums[0]/totals[0] if totals[0] else 0])
            if i in (10,50,100,500):
                blocks.append([f'前 {i} 词',*sums]);prev=sums.copy()
        if points and points[-1][0]!=i:points.append([i,1 if totals[0] else 0])
        if blocks and blocks[-1][0]=='前 500 词':blocks.append(['其余',*[s-p for s,p in zip(sums,prev)]])
        blocks.append(['全部',*sums])
        return dict(points=points,hit=hit,blocks=[[label,*[v/totals[j] if totals[j] and not(j==1 and totals[4]) else None for j,v in enumerate(row)]] for label,*row in blocks])
    if mode=='词根钻取':
        db.execute('create temp table roots(name,part)')
        db.executemany('insert into roots values(?,?)',((name,part) for name, in db.execute('select name from chosen') for part in parts(name)-set(opt.drill)))
        db.execute('create index temp.root_name on roots(name)')
    source={'变体归组':'c.family','词根钻取':'roots.part','商品分布':"coalesce(nullif(f.asin,''),'未知商品')",
            '价格带':"case when price is null or price<=0 then '未知' when price<50 then '<50' when price<100 then '50–<100' when price<200 then '100–<200' when price<500 then '200–<500' else '≥500' end"}[mode]
    extra={'词根钻取':'join roots on roots.name=f.name','价格带':'left join products p on p.asin=f.asin'}.get(mode,'')
    total=db.execute('select sum(purchases) from chosen').fetchone()[0]
    rows=db.execute(f'''select {source} label,count(distinct f.name) terms,count(distinct case when f.orders>0 then f.name end) selling,
        count(distinct nullif(f.asin,'')) products,sum(f.clicks) clicks,sum(f.orders) purchases,sum(f.cost) spend,
        sum(f.orders)/sum(f.clicks) cvr,sum(f.cost)/sum(f.clicks) cpc,sum(f.cost)/sum(f.sales) acos,sum(f.orders)/? share,
        case when count(f.halo)=count(*) then sum(f.halo)/sum(f.sales) end halo_share,count(*) over() groups_count
        from sample f join chosen c on c.name=f.name {extra} group by 1
        order by purchases desc,clicks desc,label limit 100 offset ?''',(total,(opt.page-1)*100)).fetchall()
    return dict(breakdown=[dict(r) for r in rows],group_count=rows[0]['groups_count'] if rows else 0)


def parts(name):
    words=SIZE.sub(r'\1x\2',name).split()
    return set(words)|{a+' '+b for a,b in zip(words,words[1:])}


def read_excel(encoded):
    import base64,io,zipfile
    from fastapi import HTTPException
    from openpyxl import load_workbook
    from app.historical_keywords import normalize
    try:
        data=io.BytesIO(base64.b64decode(encoded,validate=True))
        with zipfile.ZipFile(data) as archive:
            if len(archive.infolist())>300 or sum(i.file_size for i in archive.infolist())>16000000:raise ValueError
        book=load_workbook(data,read_only=True,keep_links=False)
        try:
            words=set()
            sheet=book.worksheets[0];sheet.reset_dimensions()
            for i,(cell,) in enumerate(sheet.iter_rows(max_col=1)):
                if cell.data_type=='f':raise ValueError
                word=normalize(str(cell.value or ''))
                if not i and word in ('关键词','搜索词','keyword','search term'):continue
                if i>5000:raise ValueError
                if word:words.add(word)
            if not words:raise ValueError
            return words
        finally:book.close()
    except Exception:raise HTTPException(422,'请上传有效的 XLSX，第一列放搜索词，最多 5000 行，不能包含公式。') from None
