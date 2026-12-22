"""Versioned Amazon reports, evidence-based attribution and non-additive period safety."""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Integer, String, Text, select, func
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database import Base
from app.material_registry import MaterialRecord, digest, dumps, norm, now, product_index, related_products
from app.sales_workbooks import read_sales_workbook

MATCHING_VERSION = 4


class SalesReport(Base):
    __tablename__ = 'sales_reports'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(80), index=True)
    author: Mapped[str] = mapped_column(String(80))
    filename: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    account: Mapped[str] = mapped_column(String(80), default='')
    marketplace: Mapped[str] = mapped_column(String(20), default='')
    currency: Mapped[str] = mapped_column(String(8), default='')
    start: Mapped[str] = mapped_column(String(10), default='')
    end: Mapped[str] = mapped_column(String(10), default='')
    family: Mapped[str] = mapped_column(String(64), index=True, default='')
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[str] = mapped_column(Text, default='{}')
    report: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(String(40))
    committed_at: Mapped[str] = mapped_column(String(40), default='')


class SalesComparisonPreset(Base):
    __tablename__ = 'sales_comparison_presets'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(120))
    settings: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))


class SalesFact(Base):
    __tablename__ = 'sales_facts'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    import_id: Mapped[str] = mapped_column(String(36), index=True)
    identity: Mapped[str] = mapped_column(String(64), index=True)
    start: Mapped[str] = mapped_column(String(10), index=True)
    end: Mapped[str] = mapped_column(String(10))
    row_number: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    metrics: Mapped[str] = mapped_column(Text)
    attribution: Mapped[str] = mapped_column(Text)
    audit: Mapped[str] = mapped_column(Text, default='[]')
    revision: Mapped[int] = mapped_column(Integer, default=1)


FIELDS = {
    'ads': {
        'term':['搜索词','Customer search term','Search term'],
        'date':['日期','Date','日期范围','Date range'],
        'asin':['广告ASIN','Advertised ASIN','推广的商品编号','Advertised product ID','Advertised product ASIN'],
        'seller_sku':['广告SKU','Advertised SKU','Seller SKU','online_sku','推广的商品 SKU','Advertised product SKU','SKU'],
        'campaign':['广告活动名称','Campaign Name'], 'ad_group':['广告组名称','Ad Group Name'],
        'portfolio':['广告组合名称','Portfolio Name'], 'marketplace':['国家/地区','Country','推广的商品站点','Advertised product marketplace'],
        'currency':['货币','Currency','预算货币','Budget currency'], 'impressions':['展示量','Impressions'], 'clicks':['点击量','Clicks'],
        'spend':['花费','Spend','总成本','Total cost','Cost'], 'ad_sales':['7天总销售额','7 Day Total Sales','销售额','Sales'],
        'ad_orders':['7天总订单数(#)','7 Day Total Orders (#)','购买量','Purchases'],
        'ad_units':['7天总销售量(#)','7 Day Total Units (#)','已售商品数量','Units sold']},
    'business': {
        'parent_asin':['（父）ASIN','(Parent) ASIN'], 'asin':['（子）ASIN','(Child) ASIN','ASIN'],
        'seller_sku':['SKU','Seller SKU','online_sku'], 'title':['标题','Title'],
        'sessions':['会话数 - 总计','Sessions - Total'], 'page_views':['页面浏览量 - 总计','Page Views - Total'],
        'units':['已订购商品数量','Units Ordered'], 'sales':['已订购商品销售额','Ordered Product Sales'],
        'orders':['订单商品总数','Total Order Items']}}
METRICS = {'sales':'销售额','units':'订购数量','orders':'订单商品总数','sessions':'会话数','page_views':'页面浏览量',
           'spend':'广告花费','ad_sales':'广告归因销售额','ad_orders':'广告归因订单','ad_units':'广告归因销量',
           'impressions':'展示量','clicks':'点击量','ctr':'CTR','cpc':'CPC','acos':'ACOS','roas':'ROAS','unit_session_rate':'商品会话转化率','promotion_ratio':'推广占比'}
BASE_METRICS = {'business':('sales','units','orders','sessions','page_views'),
                'ads':('spend','ad_sales','ad_orders','ad_units','impressions','clicks')}
GROUPS = {'sales':'销售','asin':'ASIN','parent_asin':'父 ASIN','seller_sku':'Seller SKU（online_sku）','link_name':'业务链接',
          'spu':'SPU料号','sku':'内部SKU','series':'产品系列','branch':'细化分支','size':'产品尺寸','product_type':'产品类型',
          'department':'部门','team':'团队','group':'小组','account':'店铺账号','marketplace':'站点','campaign':'广告活动','uploader':'报表上传者'}
COUNTRIES = {'美国':'US','United States':'US','加拿大':'CA','英国':'UK','德国':'DE','法国':'FR','意大利':'IT','西班牙':'ES','日本':'JP','澳大利亚':'AU'}
MONEY = {'US':'USD','CA':'CAD','UK':'GBP','DE':'EUR','FR':'EUR','IT':'EUR','ES':'EUR','JP':'JPY','AU':'AUD'}
MARKETPLACE_DOMAINS = {'COM':'US','CA':'CA','CO.UK':'UK','DE':'DE','FR':'FR','IT':'IT','ES':'ES','CO.JP':'JP','COM.AU':'AU'}
DIMENSION_CHAINS = [('department','team','group','sales'),('account','marketplace','link_name','asin','seller_sku'),
                    ('product_type','series','branch','spu','size')]


def mapping(kind, headers):
    # Prefer full semantic names. A bilingual header may contain either name,
    # but generic substring matching would confuse parent IDs and halo sales.
    result={}
    for key,names in FIELDS[kind].items():
        aliases={norm(v) for v in names}
        exact=[i for i,h in enumerate(headers) if norm(h) in aliases]
        bilingual=[i for i,h in enumerate(headers)
                   if any(norm(part) in aliases for part in re.split(r'\s*[-—–|｜\n]\s*',str(h)) if part.strip())]
        candidates=exact or bilingual
        result[key]=candidates[0] if len(candidates)==1 else -1
    return result


def marketplace_code(raw):
    text=str(raw).strip()
    upper=text.upper()
    if upper.startswith('AMAZON.'):
        return MARKETPLACE_DOMAINS.get(upper[7:],upper)
    return COUNTRIES.get(text,COUNTRIES.get(upper,upper))


def report_kind(headers):
    ads=mapping('ads',headers)
    if ads['date']>=0 and ads['spend']>=0 and any(ads[k]>=0 for k in ('asin','seller_sku')): return 'ads'
    if mapping('business',headers)['sales']>=0 and any(mapping('business',headers)[k]>=0 for k in ('asin','seller_sku')): return 'business'
    return ''


def as_date(raw):
    text=str(raw).strip()
    chinese=re.fullmatch(r'(\d{4})年(\d{1,2})月(\d{1,2})日?',text)
    if chinese:
        try:return date(*map(int,chinese.groups())).isoformat()
        except ValueError:raise ValueError('日期格式应为有效的年、月、日。') from None
    for fmt in ('%Y-%m-%d','%Y-%m-%d %H:%M:%S','%Y/%m/%d','%m/%d/%Y'):
        try:return datetime.strptime(text,fmt).date().isoformat()
        except ValueError:pass
    raise ValueError('日期格式应为 YYYY-MM-DD。')


def ad_daily_date(raw):
    """Accept daily exports, including a same-day range; never invent daily totals."""
    text=str(raw).strip()
    try:return as_date(text)
    except ValueError:pass
    parts=re.split(r'\s+(?:-|—|–|to)\s+|\s*[至到~～]\s*',text,flags=re.I)
    if len(parts)!=2:
        raise ValueError('广告日期无法识别，请使用包含完整年月日的按日报表。')
    first,last=(as_date(part) for part in parts)
    if first>last:raise ValueError('广告日期范围的开始日期不能晚于结束日期。')
    if first!=last:
        raise ValueError(f'本行是 {first} 至 {last} 的多日汇总，无法还原每日数据；请在亚马逊选择“每日”时间粒度重新导出，不会将总金额摊入或重复计入每天。')
    return first


def filename_period(filename):
    """Suggest only a date range, never reinterpret a single export timestamp as a period."""
    name=Path(str(filename).replace('\\','/')).stem
    full=list(re.finditer(r'(?<!\d)(20\d{2})[年./_-]?(\d{1,2})[月./_-]?(\d{1,2})日?(?!\d)',name))
    try:
        if len(full)==2:
            first,last=(date(*map(int,m.groups())) for m in full)
        elif len(full)==1:
            first=date(*map(int,full[0].groups()))
            tail=name[full[0].end():]
            short=re.fullmatch(r'\s*(?:至|到|~|～|—|–|-|_)\s*(\d{1,2})[月./_-](\d{1,2})日?(?:\D.*)?',tail)
            if not short:return None
            month,day=map(int,short.groups());last=date(first.year+(month<first.month),month,day)
        else:
            short=re.search(r'(?<![\d.-])(\d{1,2})[月./](\d{1,2})日?\s*(?:至|到|~|～|—|–|-)\s*(\d{1,2})[月./](\d{1,2})日?(?!\d)',name)
            if not short:return None
            month,day,end_month,end_day=map(int,short.groups())
            first=date(date.today().year,month,day);last=date(first.year+(end_month<month),end_month,end_day)
        if first>last:return None
        return {'start':first.isoformat(),'end':last.isoformat(),'basis':'文件名日期范围（请核对；未标年份时按当前年建议）'}
    except ValueError:return None


def number(raw,key):
    text=str(raw).strip()
    if not text: raise ValueError(METRICS[key]+'为空，不能当作零。')
    text=re.sub(r'^(?:USD|CAD|AUD|EUR|GBP|JPY|[$€£¥])\s*','',text)
    if not re.fullmatch(r'-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',text):
        raise ValueError(METRICS[key]+'不是有效数字。')
    value=Decimal(text.replace(',',''))
    if key not in ('sales','ad_sales') and value<0:raise ValueError(METRICS[key]+'不能为负数。')
    if key not in ('sales','ad_sales','spend') and value!=value.to_integral_value():raise ValueError(METRICS[key]+'应为整数。')
    return str(value)


def registry(session):
    links=[];aliases=[]
    for row in session.scalars(select(MaterialRecord).where(MaterialRecord.kind.in_(['links','aliases']),MaterialRecord.deleted==False,MaterialRecord.active==True).order_by(MaterialRecord.id)):
        if row.kind=='links':links.append(row)
        else:aliases.append(json.loads(row.content))
    data={r.id:json.loads(r.content) for r in links}
    by_sku=defaultdict(list);by_asin=defaultdict(list)
    for row in links:
        by_sku[data[row.id].get('seller_sku','')].append(row)
        by_asin[data[row.id].get('asin','').upper()].append(row)
    products=product_index(session)
    component_bundles=defaultdict(set)
    for bundle,edges in products[1].items():
        for edge in edges:
            component_bundles[edge['data']['component_sku'].upper()].add(bundle)
    return {'links':links,'data':data,'by_sku':by_sku,'by_asin':by_asin,'aliases':aliases,
            'products':products,'component_bundles':component_bundles}


def normalize_bundle(candidates,index,dims,ambiguous,evidence):
    """Use explicit component edges before any legacy package suffix fallback."""
    bundles=index['products'][1]
    keys={index['data'][r.id].get('sku','') or index['data'][r.id].get('seller_sku','') for r in candidates}
    keys.discard('')
    choices=[{key.upper()} if key.upper() in bundles else index['component_bundles'].get(key.upper(),set()) for key in keys]
    if not any(choices):return [],[],False
    common=set.intersection(*choices) if choices else set()
    if len(common)!=1:
        ambiguous['bundle_sku']=sorted(set.union(*choices))
        evidence.append('组合关系存在多个候选或未覆盖全部内部 SKU，保留待核对，不按包裹后缀强行合并')
        return sorted(keys),[],True
    bundle=next(iter(common))
    edges=bundles[bundle]
    components=sorted({e['data']['component_sku'] for e in edges})
    spus={c.split('_')[0].upper() for c in components}
    if (dims.get('spu') and dims['spu'].upper() not in spus) or 'spu' in ambiguous:
        ambiguous['bundle_sku']=[bundle]
        evidence.append('组合关系与链接 SPU 归属不一致，保留待核对')
        return components,[],True
    dims['sku']=edges[0]['data']['bundle_sku']
    ambiguous.pop('sku',None)
    if not dims.get('spu') and len(spus)==1:dims['spu']=next(iter(spus))
    evidence.append('按组合 SKU 关系表归并完整产品：'+dims['sku']+'；报表指标仅累计一次')
    sources=[{'id':e['id'],'bundle_sku':e['data']['bundle_sku'],
              'component_sku':e['data']['component_sku'],'package':e['data'].get('package',''),
              'source':e['source']} for e in edges]
    return components,sources,True


def match_fact(data,meta,index,link_id='',product_id=''):
    def scoped(rows):
        return [r for r in rows if (not meta.get('account') or index['data'][r.id].get('account')==meta['account'])
                and (not meta.get('marketplace') or index['data'][r.id].get('marketplace')==meta['marketplace'])]
    sku=scoped(index['by_sku'].get(data.get('seller_sku',''),[])) if data.get('seller_sku') else []
    asin=scoped(index['by_asin'].get(data.get('asin','').upper(),[])) if data.get('asin') else []
    # Either identifier suffices. Seller SKU narrows shared-ASIN ownership; never require an intersection.
    all_candidates=list({r.id:r for r in [*sku,*asin]}.values())
    candidates=(sku or asin)[:]
    evidence=[]
    if sku:evidence.append('online_sku 独立命中对应关系')
    if asin:evidence.append('ASIN 独立命中对应关系')
    if not all_candidates:evidence.append('未命中链接对应关系')
    if sku and asin and {r.id for r in sku}!={r.id for r in asin}:
        evidence.append('两种标识的候选不同，自动归属优先使用更具体的 online_sku 对应关系；全部候选保留供核对')
    if link_id:
        candidates=[r for r in all_candidates if r.id==link_id]
        if not candidates:raise HTTPException(422,'所选链接不是本条记录的匹配候选。')
        evidence.append('用户确认链接')
    # Sales and organizational ownership come only from the user's relationship table.
    dims={};ambiguous={}
    for field in ('sales','link_name','spu','sku','department','team','group','account','marketplace'):
        values=sorted({json.loads(r.content).get(field,'') for r in candidates}-{''})
        if len(values)==1:dims[field]=values[0]
        elif values:ambiguous[field]=values
    package_skus,bundle_relations,explicit_bundle=normalize_bundle(candidates,index,dims,ambiguous,evidence)
    if not explicit_bundle and 'sku' in ambiguous and dims.get('spu'):
        parts=[re.fullmatch(r'(.+)_P\d+',v,re.I) for v in ambiguous['sku']]
        if all(parts) and len({m.group(1).casefold() for m in parts})==1:
            package_skus=ambiguous.pop('sku')
            dims['sku']=parts[0].group(1)
            evidence.append('P1/P2 等为同一产品的包裹，按产品 SKU 汇总一次：'+' / '.join(package_skus))
    product_candidates={}
    for row in candidates:
        for edge in related_products(row,index['products'])['product_relations']:
            if edge['product']:product_candidates[edge['product']['id']]=edge['product']
    selected_products=list(product_candidates.values())
    if product_id:
        if product_id not in product_candidates:raise HTTPException(422,'所选规格不是该链接的产品候选。')
        selected_products=[product_candidates[product_id]];evidence.append('用户确认产品规格')
    for field in ('series','branch','size','product_type'):
        values=sorted({r['data'].get(field,'') for r in selected_products}-{''})
        if len(values)==1 and all(r['data'].get(field) for r in selected_products):dims[field]=values[0]
        elif values:ambiguous[field]=values
    for field in ('asin','seller_sku','parent_asin','campaign'):
        if data.get(field):dims[field]=data[field]
    dims.update({k:v for k,v in meta.items() if k in ('account','marketplace') and v})
    status='ambiguous' if ambiguous else 'matched' if candidates else 'unmatched'
    return {'status':status,'dimensions':dims,'ambiguous':ambiguous,'evidence':evidence,'package_skus':package_skus,
            'bundle_relations':bundle_relations,
            'candidate_links':[{'id':r.id,'data':json.loads(r.content),'matched_by':(['online_sku'] if r in sku else [])+(['asin'] if r in asin else [])} for r in all_candidates],
            'candidate_products':[{'id':r['id'],'data':r['data'],'source':r['source']} for r in product_candidates.values()],
            'selected_link':link_id,'selected_product':product_id,'matched_at':now(),'matching_version':MATCHING_VERSION}


class ImportSettings(BaseModel):
    model_config=ConfigDict(extra='forbid')
    sheet:str
    kind:str=Field(pattern='^(business|ads)$')
    account:str=Field(max_length=80)
    marketplace:str=Field(max_length=20)
    currency:str=Field(pattern='^[A-Z]{3}$')
    start:str=''
    end:str=''
    period_mode:str=Field(default='week',pattern='^(week|custom)$')
    mapping:dict[str,int]
    shared:bool=False
    selected_sales:list[str]=Field(default_factory=list,max_length=1000)


FilterValues = dict[str, str | list[str]]


def filter_matches(dimensions, filters):
    return all(not value or dimensions.get(key) in (value if isinstance(value,list) else [value])
               for key,value in filters.items())


def comparison_link_key(dimensions):
    # Select a whole business link, including all its ASINs, without merging names across stores/sellers.
    return digest([dimensions.get(k,'') for k in ('sales','account','marketplace')]+
                  [dimensions.get('link_name') or dimensions.get('asin') or dimensions.get('seller_sku','')])


class AnalyzeInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scope:str=Field(default='default',pattern='^(default|mine|shared|all|visible)$')
    kind:str=Field(default='business',pattern='^(business|ads)$')
    start:str=''
    end:str=''
    currency:str=Field(default='USD',pattern='^[A-Z]{3}$')
    owner_id:str=''
    batch_id:str=''
    group_by:str='sales'
    filters:FilterValues=Field(default_factory=dict,max_length=20)
    link_keys:list[str]=Field(default_factory=list,max_length=1000)
    q:str=Field(default='',max_length=200)
    metric:str='sales'
    compare:list[str]=Field(default_factory=list,max_length=4)
    grain:str=Field(default='day',pattern='^(day|week|month)$')


class ResolveInput(BaseModel):
    link_id:str=''
    product_id:str=''
    revision:int=Field(ge=1)


class PeriodComparisonInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    start:str=''
    end:str=''
    currency:str=Field(default='USD',pattern='^[A-Z]{3}$')
    filters:FilterValues=Field(default_factory=dict,max_length=20)
    base_sales:str=Field(default='',max_length=120)
    peer_sales:str=Field(default='',max_length=120)
    base_filters:FilterValues=Field(default_factory=dict,max_length=20)
    peer_filters:FilterValues=Field(default_factory=dict,max_length=20)
    base_links:list[str]=Field(default_factory=list,max_length=1000)
    peer_links:list[str]=Field(default_factory=list,max_length=1000)


class ComparisonPresetInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=120)
    settings:PeriodComparisonInput


class SharingInput(BaseModel):
    shared:bool
    archived:bool=False


def serialize_report(row,user):
    return {key:getattr(row,key) for key in ('id','owner_id','author','filename','status','kind','account','marketplace','currency','start','end','shared','archived','created_at','committed_at')} | {
        'metadata':json.loads(row.metadata_json),'report':json.loads(row.report),'can_edit':row.owner_id==user['id']}


def describe_sales_sheets(sheets,filename,index):
    details=[]
    for sheet in sheets:
        kind=report_kind(sheet['headers']);maps=mapping(kind,sheet['headers']) if kind else {}
        dates=set();accounts=set();sites=set();currencies=set();date_errors=[]
        for row in sheet['rows']:
            values=row['values'];data={k:values[i].strip() if 0<=i<len(values) else '' for k,i in maps.items()}
            if kind=='ads':
                try:dates.add(ad_daily_date(data.get('date','')))
                except ValueError as error:date_errors.append({'row':row['row'],'message':str(error)})
            if data.get('currency'):currencies.add(data['currency'].upper())
            if data.get('marketplace'):sites.add(marketplace_code(data['marketplace']))
            for link in (index['by_sku'].get(data.get('seller_sku',''),[]) or index['by_asin'].get(data.get('asin','').upper(),[])):
                d=index['data'][link.id]
                accounts.add(d['account']);sites.add(d['marketplace'])
        metadata={'account':next(iter(accounts)) if len(accounts)==1 else '',
                  'marketplace':next(iter(sites)) if len(sites)==1 else '',
                  'currency':next(iter(currencies)) if len(currencies)==1 else '',
                  'start':min(dates) if dates else '', 'end':max(dates) if dates else ''}
        if not metadata['currency'] and metadata['marketplace'] in MONEY:metadata['currency']=MONEY[metadata['marketplace']]
        suggested_period=filename_period(filename) if kind=='business' else None
        if suggested_period:metadata.update({k:suggested_period[k] for k in ('start','end')})
        if kind=='business':metadata['period_mode']='week' if not suggested_period or (date.fromisoformat(metadata['end'])-date.fromisoformat(metadata['start'])).days==6 else 'custom'
        if kind=='ads':
            date_basis='逐行每日日期（不使用文件名作为广告统计日期）'
            if date_errors:date_basis+=f'；{len(date_errors)} 行无法作为每日数据导入：'+date_errors[0]['message']
        else:date_basis=suggested_period['basis'] if suggested_period else '未识别明确统计周期，页面默认建议上一个完整周，请按源表实际范围确认或自定义'
        details.append({'sheet':sheet['name'],'kind':kind,'headers':sheet['headers'],'mapping':maps,
                        'rows':len(sheet['rows']),'sample':[r['values'] for r in sheet['rows'][:3]],'suggested':metadata,
                        'date_basis':date_basis,'date_errors':date_errors[:10],
                        'context_basis':'账号/站点来自既有 ASIN 或 online_sku 对应关系；币种为源表或站点建议，请确认。'})
    return details


def sales_selection(sheet,settings,index):
    if set(settings.mapping)-set(FIELDS[settings.kind]) or any(i < -1 or i>=len(sheet['headers']) for i in settings.mapping.values()):
        raise HTTPException(422,'列映射无效。')
    counts=Counter();unknown=0
    for row in sheet['rows']:
        values=row['values'];data={k:values[i].strip() if 0<=i<len(values) else '' for k,i in settings.mapping.items()}
        attr=match_fact(data,{'account':settings.account,'marketplace':settings.marketplace.upper()},index)
        name=attr['dimensions'].get('sales')
        if name:counts[name]+=1
        else:unknown+=1
    return {'options':[{'name':name,'rows':count} for name,count in sorted(counts.items())],
            'source_rows':len(sheet['rows']),'unassigned_rows':unknown}


def parse_rows(sheet,settings,index):
    required=set(BASE_METRICS[settings.kind])|({'date'} if settings.kind=='ads' else set())
    if set(settings.mapping)-set(FIELDS[settings.kind]) or any(i < -1 or i>=len(sheet['headers']) for i in settings.mapping.values()):
        raise HTTPException(422,'列映射无效。')
    if any(settings.mapping.get(k,-1)<0 for k in required):raise HTTPException(422,'必需字段没有映射：'+','.join(k for k in required if settings.mapping.get(k,-1)<0))
    if all(settings.mapping.get(k,-1)<0 for k in ('asin','seller_sku')):raise HTTPException(422,'ASIN 或 Seller SKU 至少映射一列。')
    if not settings.account.strip() or not settings.marketplace.strip():raise HTTPException(422,'请确认店铺账号与站点。')
    if settings.kind=='business':
        try:start,end=as_date(settings.start),as_date(settings.end)
        except ValueError as error:raise HTTPException(422,'业务报告需要明确的统计开始和结束日期。') from error
        if start>end:raise HTTPException(422,'统计开始日期不能晚于结束日期。')
        if settings.period_mode=='week' and (date.fromisoformat(end)-date.fromisoformat(start)).days>6:
            raise HTTPException(422,'按周上传的统计周期最多 7 天（含首尾）；如需上传更长周期，请切换为自定义时间范围。')
    facts=[];errors=[];seen={};duplicates=0
    for row in sheet['rows']:
        values=row['values'];data={key:values[i].strip() if 0<=i<len(values) else '' for key,i in settings.mapping.items()}
        attribution=match_fact(data,{'account':settings.account,'marketplace':settings.marketplace.upper()},index)
        if attribution['dimensions'].get('sales') not in settings.selected_sales:continue
        try:
            if not data.get('asin') and not data.get('seller_sku'):raise ValueError('ASIN 和 Seller SKU 均为空。')
            metrics={key:number(data.get(key,''),key) for key in BASE_METRICS[settings.kind]}
            first,last=(ad_daily_date(data['date']),)*2 if settings.kind=='ads' else (start,end)
            if data.get('currency') and data['currency'].upper()!=settings.currency:raise ValueError('本行币种与批次币种不一致，请分别导入。')
            if data.get('marketplace') and marketplace_code(data['marketplace'])!=settings.marketplace.upper():raise ValueError('本行国家/地区与批次站点不一致。')
            if settings.kind=='ads':
                header=sheet['headers'][settings.mapping['ad_sales']]
                data['_ad_attribution_basis']='7_day' if norm(header) in {norm(v) for v in ('7天总销售额','7 Day Total Sales')} else 'source_report'
            identifiers={k:data.get(k,'') for k in ('asin','seller_sku','parent_asin','campaign','ad_group','portfolio')}
            if settings.kind=='ads' and data.get('term'):identifiers['term']=' '.join(data['term'].casefold().split())
            identity=digest([settings.kind,settings.account,settings.marketplace.upper(),settings.currency,first,last,identifiers])
            if identity in seen:
                if seen[identity]!=metrics:raise ValueError('相同粒度存在不同指标，需核对源表，未自动相加。')
                duplicates+=1;continue
            seen[identity]=metrics
            facts.append({'identity':identity,'start':first,'end':last,'row':row['row'],'data':data,'metrics':metrics,'attribution':attribution})
        except (ValueError,InvalidOperation) as error:errors.append({'row':row['row'],'message':str(error)})
    return facts,errors,duplicates


def report_summary(facts,errors,duplicates):
    return {'matching_version':MATCHING_VERSION,'rows':len(facts),'duplicates':duplicates,'invalid':len(errors),'errors':errors[:50],
            'matches':dict(Counter(f['attribution']['status'] for f in facts)),
            'totals':totals([f['metrics'] for f in facts])}


def totals(rows):
    values={};counts=Counter()
    for row in rows:
        for key,value in row.items():values[key]=values.get(key,Decimal(0))+Decimal(str(value));counts[key]+=1
    result={key:float(value) for key,value in values.items()}
    for name,numerator,denominator in [('ctr','clicks','impressions'),('cpc','spend','clicks'),('acos','spend','ad_sales'),('roas','ad_sales','spend'),('unit_session_rate','units','sessions'),('promotion_ratio','spend','sales')]:
        result[name]=float(values[numerator]/values[denominator]) if values.get(denominator) and numerator in values else None
    if values.get('sales',0)<=0:result['promotion_ratio']=None
    return result


def build_sales_router(engine,directory):
    router=APIRouter(prefix='/api/sales-analysis',tags=['sales-analysis'])
    root=Path(directory)/'sales-reports'

    def user(request):
        if engine is None:raise HTTPException(503,'数据分析需要数据库。')
        return request.state.user or {'id':'local-preview','username':'本地测试','display_name':'本地测试','role':'admin'}

    def privileged(who):return who.get('role')=='admin' or who.get('username','').casefold()=='yangjialong'

    def visible(row,who):return row.status!='removed' and (row.owner_id==who['id'] or row.status=='committed' and (privileged(who) or row.shared))

    def resolve_scope(who,scope):
        if scope not in ('default','mine','shared','all','visible'):raise HTTPException(422,'未知数据范围。')
        if scope=='all' and not privileged(who):raise HTTPException(403,'当前账号不能查看全部报表。')
        return ('all' if privileged(who) else 'mine') if scope=='default' else scope

    def in_scope(row,who,scope='default'):
        scope=resolve_scope(who,scope)
        if row.status=='removed':return False
        if scope=='mine':return row.owner_id==who['id']
        if scope=='shared':return row.shared and row.status=='committed'
        return visible(row,who)

    def get_batch(session,identifier,who,write=False):
        row=session.scalar(select(SalesReport).where(SalesReport.id==str(identifier)).with_for_update()) if write else session.get(SalesReport,str(identifier))
        if not row or not visible(row,who) or write and row.owner_id!=who['id']:raise HTTPException(404,'报表不存在或无权操作。')
        return row

    @router.get('/options')
    def options(request:Request,scope:str='default'):
        who=user(request)
        scope=resolve_scope(who,scope)
        with Session(engine) as session:
            batches=[r for r in session.scalars(select(SalesReport).where(SalesReport.status=='committed')) if in_scope(r,who,scope)]
            fields=defaultdict(set)
            for fact in session.scalars(select(SalesFact).where(SalesFact.import_id.in_([r.id for r in batches]))):
                for k,v in json.loads(fact.attribution)['dimensions'].items():
                    if k in GROUPS and v:fields[k].add(v)
            return {'user':who,'can_view_all':privileged(who),'groups':GROUPS,'metrics':METRICS,'fields':{k:sorted(v) for k,v in fields.items()},
                    'owners':list({r.owner_id:{'id':r.owner_id,'name':r.author} for r in batches}.values()),
                    'currencies':sorted({r.currency for r in batches}),
                    'periods':[{'id':r.id,'kind':r.kind,'start':r.start,'end':r.end,'filename':r.filename,'archived':r.archived} for r in batches]}

    @router.post('/dimension-options')
    def dimension_options(settings:AnalyzeInput,request:Request):
        who=user(request)
        settings.scope=resolve_scope(who,settings.scope)
        if set(settings.filters)-set(GROUPS):raise HTTPException(422,'未知分析维度。')
        with Session(engine) as session:
            batches=[r for r in session.scalars(select(SalesReport).where(SalesReport.status=='committed',SalesReport.kind==settings.kind,SalesReport.currency==settings.currency).order_by(SalesReport.committed_at.desc(),SalesReport.id.desc()))
                     if in_scope(r,who,settings.scope) and (not r.archived or settings.batch_id==r.id) and (not settings.owner_id or r.owner_id==settings.owner_id) and (not settings.batch_id or r.id==settings.batch_id)]
            active={};families=set()
            for batch in batches:
                if batch.family in families:continue
                families.add(batch.family);active[batch.id]=batch
            rows=[];seen=set()
            for fact in session.scalars(select(SalesFact).where(SalesFact.import_id.in_(active))):
                if fact.identity in seen:continue
                seen.add(fact.identity)
                if settings.start and fact.start<settings.start or settings.end and fact.end>settings.end:continue
                attr=json.loads(fact.attribution);dims=attr['dimensions']
                if settings.q and settings.q.casefold() not in dumps([json.loads(fact.content),dims]).casefold():continue
                variants=attr.get('candidate_products',[])
                if attr.get('selected_product'):variants=[v for v in variants if v['id']==attr['selected_product']]
                # Expand only selectable relation candidates, never monetary or quantity facts.
                for product in variants or [None]:
                    values=dict(dims)
                    if product:
                        values.update({k:v for k,v in product['data'].items() if k in ('product_type','series','branch','spu','size') and v})
                    rows.append(values)
            fields={}
            for chain in DIMENSION_CHAINS:
                for position,key in enumerate(chain):
                    ignored=set(chain[position:])
                    filters={k:v for k,v in settings.filters.items() if v and k not in ignored}
                    fields[key]=sorted({r[key] for r in rows if r.get(key) and filter_matches(r,filters)})
            return {'fields':fields,'hierarchy':DIMENSION_CHAINS}

    @router.post('/imports/preview')
    async def preview(request:Request,file:UploadFile=File(...)):
        who=user(request);raw=await file.read(10*1024*1024+1)
        if len(raw)>10*1024*1024:raise HTTPException(413,'文件最多 10 MB。')
        extension=Path(file.filename or '').suffix.lower()
        if extension not in ('.xlsx','.xls'):raise HTTPException(422,'请上传 XLSX 或 XLS 报表。')
        sheets=read_sales_workbook(raw);identifier=str(uuid4());root.mkdir(parents=True,exist_ok=True)
        with Session(engine) as session:
            index=registry(session)
            details=describe_sales_sheets(sheets,file.filename,index)
            (root/(identifier+extension)).write_bytes(raw)
            session.add(SalesReport(id=identifier,owner_id=who['id'],author=who.get('display_name') or who['username'],
                filename=Path(file.filename.replace('\\','/')).name[:255],file_hash=hashlib.sha256(raw).hexdigest(),status='preview',kind='',
                account='',marketplace='',currency='',start='',end='',family='',shared=False,archived=False,payload=dumps(sheets),
                metadata_json=dumps({'sheets':details}),report='{}',created_at=now(),committed_at=''))
            session.commit()
        return {'id':identifier,'filename':file.filename,'sheets':details}

    def prepare(session,batch,settings):
        sheet=next((s for s in json.loads(batch.payload) if s['name']==settings.sheet),None)
        if not sheet:raise HTTPException(422,'工作表不存在。')
        index=registry(session);selection=sales_selection(sheet,settings,index)
        settings.selected_sales=sorted(set(settings.selected_sales))
        if not settings.selected_sales:raise HTTPException(422,'请先勾选本次要导入的销售。')
        if set(settings.selected_sales)-{o['name'] for o in selection['options']}:raise HTTPException(422,'销售选项已变化，请刷新识别后重新勾选。')
        facts,errors,duplicates=parse_rows(sheet,settings,index)
        selected_rows=sum(o['rows'] for o in selection['options'] if o['name'] in settings.selected_sales)
        return facts,errors,duplicates,selection|{'selected_rows':selected_rows,'excluded_rows':selection['source_rows']-selected_rows}

    @router.post('/imports/{identifier}/sales-options')
    def detect_sales(identifier:UUID,settings:ImportSettings,request:Request):
        who=user(request)
        with Session(engine) as session:
            batch=get_batch(session,identifier,who,True)
            sheet=next((s for s in json.loads(batch.payload) if s['name']==settings.sheet),None)
            if not sheet:raise HTTPException(422,'工作表不存在。')
            if not settings.account.strip() or not settings.marketplace.strip():raise HTTPException(422,'请先确认店铺账号与站点。')
            return sales_selection(sheet,settings,registry(session))

    @router.post('/imports/{identifier}/check')
    def check(identifier:UUID,settings:ImportSettings,request:Request):
        who=user(request)
        with Session(engine) as session:
            batch=get_batch(session,identifier,who)
            if batch.owner_id!=who['id']:raise HTTPException(404,'报表不存在。')
            facts,errors,duplicates,selection=prepare(session,batch,settings)
            return report_summary(facts,errors,duplicates)|{'sample':facts[:8],'selection':selection}

    @router.post('/imports/{identifier}/confirm')
    def confirm(identifier:UUID,settings:ImportSettings,request:Request):
        who=user(request)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            batch=get_batch(session,identifier,who,True)
            if batch.status=='committed':return serialize_report(batch,who)
            facts,errors,duplicates,selection=prepare(session,batch,settings)
            if errors:raise HTTPException(422,'存在无效数据行，请先在核对预览中处理；未导入任何指标。')
            if not facts:raise HTTPException(422,'没有可导入的指标行。')
            first,last=min(f['start'] for f in facts),max(f['end'] for f in facts)
            family=digest([settings.kind,settings.account,settings.marketplace.upper(),settings.currency,first,last,settings.selected_sales])
            # Serialise same-period imports in PostgreSQL; all source files remain archived.
            if engine.dialect.name=='postgresql':
                from sqlalchemy import text
                session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':int(family[:15],16)})
            previous=session.scalar(select(SalesReport).where(SalesReport.owner_id==who['id'],SalesReport.file_hash==batch.file_hash,
                SalesReport.family==family,SalesReport.status=='committed',SalesReport.metadata_json==dumps(settings.model_dump())))
            if previous:
                batch.status='duplicate';batch.archived=True;batch.shared=False
                batch.metadata_json=dumps({'duplicate_of':previous.id});batch.report=dumps({'rows':0})
                session.commit()
                return serialize_report(previous,who)|{'duplicate_import':True}
            for item in facts:
                session.add(SalesFact(id=str(uuid4()),import_id=batch.id,identity=item['identity'],start=item['start'],end=item['end'],row_number=item['row'],
                    content=dumps(item['data']),metrics=dumps(item['metrics']),attribution=dumps(item['attribution']),audit='[]',revision=1))
            for key,value in {'kind':settings.kind,'account':settings.account,'marketplace':settings.marketplace.upper(),'currency':settings.currency,
                              'start':first,'end':last,'family':family,'shared':settings.shared,'status':'committed','committed_at':now()}.items():setattr(batch,key,value)
            batch.metadata_json=dumps(settings.model_dump());batch.report=dumps(report_summary(facts,errors,duplicates)|{'selection':selection})
            session.commit();return serialize_report(batch,who)

    @router.get('/imports')
    def imports(request:Request,scope:str='default'):
        who=user(request)
        scope=resolve_scope(who,scope)
        with Session(engine) as session:
            rows=[r for r in session.scalars(select(SalesReport).order_by(SalesReport.created_at.desc())) if in_scope(r,who,scope)]
            index=registry(session) if any(r.status=='preview' and r.owner_id==who['id'] for r in rows) else None
            result=[]
            for row in rows:
                item=serialize_report(row,who)
                if row.status=='preview' and row.owner_id==who['id']:
                    # Existing uploads can resume with today's recognizer without
                    # changing archived originals or previously committed facts.
                    item['metadata']={'sheets':describe_sales_sheets(json.loads(row.payload),row.filename,index)}
                result.append(item)
            return result

    @router.post('/imports/{identifier}/rematch')
    def rematch(identifier:UUID,request:Request):
        who=user(request)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution,refresh_attribution
            lock_attribution(session)
            batch=get_batch(session,identifier,who,True)
            if batch.status!='committed':raise HTTPException(422,'请先确认导入报表。')
            result=refresh_attribution(session,who['username'],reason='用户重新匹配',report_ids=[batch.id])
            session.flush()
            preserved=sum(bool(json.loads(r.attribution).get('selected_link') or json.loads(r.attribution).get('selected_product')) for r in session.scalars(select(SalesFact).where(SalesFact.import_id==batch.id)))
            session.commit()
            return {'updated':result['updated_facts'],'preserved_manual':preserved}

    @router.get('/imports/{identifier}/file')
    def original(identifier:UUID,request:Request):
        who=user(request)
        with Session(engine) as session:
            get_batch(session,identifier,who);batch=session.get(SalesReport,str(identifier))
            extension=Path(batch.filename).suffix.lower()
            path=root/(batch.id+('.xls' if extension=='.xls' else '.xlsx'))
            if not path.is_file():raise HTTPException(404,'原始文件暂不可用。')
            return FileResponse(path,filename=batch.filename)

    @router.put('/imports/{identifier}/visibility')
    def visibility(identifier:UUID,settings:SharingInput,request:Request):
        who=user(request)
        with Session(engine) as session:
            batch=get_batch(session,identifier,who,True);batch.shared=settings.shared;batch.archived=settings.archived
            session.commit();return serialize_report(batch,who)

    @router.get('/facts')
    def fact_list(request:Request,batch_id:str='',status:str='',scope:str='default',page:int=Query(1,ge=1),limit:int=Query(30,ge=1,le=100)):
        who=user(request)
        scope=resolve_scope(who,scope)
        with Session(engine) as session:
            batches={r.id:r for r in session.scalars(select(SalesReport).where(SalesReport.status=='committed')) if in_scope(r,who,scope) and (not batch_id or r.id==batch_id)}
            query=select(SalesFact).where(SalesFact.import_id.in_(batches)).order_by(SalesFact.import_id,SalesFact.row_number)
            items=[]
            for row in session.scalars(query):
                attr=json.loads(row.attribution)
                if status=='review' and attr['status']=='matched':continue
                if status not in ('','review') and attr['status']!=status:continue
                items.append({'id':row.id,'import_id':row.import_id,'filename':batches[row.import_id].filename,'row':row.row_number,'start':row.start,'end':row.end,
                    'data':json.loads(row.content),'metrics':json.loads(row.metrics),'attribution':attr,'revision':row.revision,
                    'audit':json.loads(row.audit),'can_edit':batches[row.import_id].owner_id==who['id']})
            return {'items':items[(page-1)*limit:page*limit],'total':len(items)}

    @router.put('/facts/{identifier}/resolve')
    def resolve(identifier:UUID,settings:ResolveInput,request:Request):
        who=user(request)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            row=session.scalar(select(SalesFact).where(SalesFact.id==str(identifier)).with_for_update())
            if not row:raise HTTPException(404,'指标记录不存在。')
            batch=get_batch(session,row.import_id,who,True)
            if row.revision!=settings.revision:raise HTTPException(409,'记录已修改，请刷新后重试。')
            attr=match_fact(json.loads(row.content),{'account':batch.account,'marketplace':batch.marketplace},registry(session),settings.link_id,settings.product_id)
            audit=json.loads(row.audit);audit.append({'actor':who['username'],'at':now(),'before':json.loads(row.attribution),'after':attr})
            row.attribution=dumps(attr);row.audit=dumps(audit);row.revision+=1;session.commit()
            return {'attribution':attr,'revision':row.revision}

    def attach_ads(session,items,settings,who,eligible):
        """Match each latest visible ad fact once to an unambiguous business period/cohort."""
        if not items:return
        candidates=list(session.scalars(select(SalesReport).where(SalesReport.status=='committed',SalesReport.kind=='ads',SalesReport.currency==settings.currency).order_by(SalesReport.committed_at.desc(),SalesReport.id.desc())))
        active={};families=set()
        for batch in candidates:
            if not in_scope(batch,who,settings.scope) or batch.archived or settings.owner_id and batch.owner_id!=settings.owner_id:continue
            if batch.family in families:continue
            families.add(batch.family);active[batch.id]=batch
        ads=list(session.scalars(select(SalesFact).where(SalesFact.import_id.in_(active))))
        if len(ads)>100000:raise HTTPException(422,'同期广告数据较多，请限定上传者或日期范围。')
        ads.sort(key=lambda r:(active[r.import_id].committed_at,r.import_id),reverse=True)
        sku_index=defaultdict(list);asin_index=defaultdict(list)
        for item in items:
            dims=item['dimensions'];key=(dims.get('account',''),dims.get('marketplace',''))
            if item['data'].get('seller_sku'):sku_index[(*key,item['data']['seller_sku'])].append(item)
            if item['data'].get('asin'):asin_index[(*key,item['data']['asin'].upper())].append(item)
            item['ad_dates']=set();item['ad_rows']=0
        seen=set()
        for ad in ads:
            if ad.identity in seen:continue
            seen.add(ad.identity);batch=active[ad.import_id];data=json.loads(ad.content)
            key=(batch.account,batch.marketplace)
            # Select the strongest identifier before applying dashboard filters.
            matches=sku_index.get((*key,data.get('seller_sku','')),[]) or asin_index.get((*key,data.get('asin','').upper()),[])
            matches=[v for v in matches if v['row'].start<=ad.start<=v['row'].end]
            if not matches:continue
            signatures={(v['row'].start,v['row'].end,v['dimensions'].get(settings.group_by,''),eligible(v),
                         tuple(v['dimensions'].get(k,'') for k,val in sorted(settings.filters.items()) if val)) for v in matches}
            if len(signatures)!=1:
                for item in matches:item['ad_ambiguous']=True
                continue
            item=matches[0]
            for k,value in json.loads(ad.metrics).items():
                item['metrics'][k]=str(Decimal(item['metrics'].get(k,'0'))+Decimal(value))
            item['ad_dates'].add(ad.start);item['ad_rows']+=1

    @router.post('/analyze')
    def analyze(settings:AnalyzeInput,request:Request):
        who=user(request)
        settings.scope=resolve_scope(who,settings.scope)
        if settings.group_by not in GROUPS or set(settings.filters)-set(GROUPS):raise HTTPException(422,'未知分析维度。')
        if settings.metric not in METRICS:raise HTTPException(422,'未知指标。')
        try:
            start=as_date(settings.start) if settings.start else ''
            end=as_date(settings.end) if settings.end else ''
        except ValueError as error:raise HTTPException(422,str(error)) from error
        if start and end and start>end:raise HTTPException(422,'开始日期不能晚于结束日期。')
        excluded=Counter();warnings=[]
        with Session(engine) as session:
            batches=[r for r in session.scalars(select(SalesReport).where(SalesReport.status=='committed',SalesReport.kind==settings.kind,SalesReport.currency==settings.currency).order_by(SalesReport.committed_at.desc(),SalesReport.id.desc()))
                     if in_scope(r,who,settings.scope) and (not r.archived or settings.batch_id==r.id) and (not settings.owner_id or r.owner_id==settings.owner_id) and (not settings.batch_id or r.id==settings.batch_id)]
            # Only the latest accessible complete export for the same scope and period is active.
            active={};families=set()
            for batch in batches:
                if batch.family in families:excluded['older_versions']+=1;continue
                families.add(batch.family);active[batch.id]=batch
            rows=list(session.scalars(select(SalesFact).where(SalesFact.import_id.in_(active))))
            if len(rows)>100000:raise HTTPException(422,'数据量较大，请先限定导入者或单个批次。')
            rows.sort(key=lambda r:(active[r.import_id].committed_at,r.import_id),reverse=True)
            seen=set();items=[]
            for row in rows:
                if row.identity in seen:excluded['duplicate_facts']+=1;continue
                seen.add(row.identity)
                if start and row.start<start or end and row.end>end:
                    if (not start or row.end>=start) and (not end or row.start<=end):excluded['partial_period']+=1
                    continue
                data=json.loads(row.content);attr=json.loads(row.attribution);dims={**attr['dimensions'],'uploader':active[row.import_id].author}
                items.append({'row':row,'data':data,'attr':attr,'dimensions':dims,'metrics':json.loads(row.metrics)})
            def eligible(item):
                return (filter_matches(item['dimensions'],settings.filters)
                        and (not settings.link_keys or comparison_link_key(item['dimensions']) in settings.link_keys)
                        and (not settings.q or settings.q.casefold() in dumps([item['data'],item['dimensions']]).casefold()))
            if settings.kind=='business':
                overlapping=set();windows=defaultdict(list)
                for i,item in enumerate(items):
                    row=item['row'];batch=active[row.import_id]
                    key=digest([batch.account,batch.marketplace,item['data'].get('asin'),item['data'].get('seller_sku'),item['data'].get('parent_asin')])
                    for other in windows[key]:
                        previous=items[other]['row']
                        if row.start<=previous.end and previous.start<=row.end:overlapping.update((i,other))
                    windows[key].append(i)
                excluded['overlapping_period']=len(overlapping)
                items=[v for i,v in enumerate(items) if i not in overlapping]
                attach_ads(session,items,settings,who,eligible)
            items=[v for v in items if eligible(v)]
            if excluded['partial_period']:warnings.append('周期汇总不能拆日：当前时间筛选只包含部分周期的记录已排除，请选择完整统计周期。')
            if excluded['overlapping_period']:warnings.append('存在重叠的业务报告周期，相关记录已排除，防止重复相加；请选择单个报表批次核对。')
            if settings.kind=='business':
                warnings.append('按销售报告的实际起止日期汇总同期广告；推广占比 = 同期广告花费 ÷ 业务销售额 × 100%，与 ACOS 不同。')
                warnings.append('广告仅汇总当前有权查看且与商品对应的已上传记录；有记录天数不代表全部广告已上传，无记录日期不补零。')
                if any(v.get('ad_ambiguous') for v in items):warnings.append('部分广告对应多个不同周期或分析对象，未重复分摊花费；请核对商品关系或切换更上级维度。')
            else:
                bases={v['data'].get('_ad_attribution_basis','7_day') for v in items}
                warnings.append('广告销售额使用源报表归因口径，不等同于业务报告总销售额；无记录的日期不补零。' if 'source_report' in bases
                                else '广告销售额为 7 天归因口径，不等同于业务报告总销售额；无记录的日期不补零。')
                if len(bases)>1:warnings.append('当前同时包含明确的 7 天归因报表与未标归因窗口的报表，请核对源报表窗口；广告花费按实际日期统计。')
            groups=defaultdict(list)
            for item in items:groups[item['dimensions'].get(settings.group_by) or '待确认 / 未匹配'].append(item)
            grouped=[{'name':name,'rows':len(values),'metrics':totals([v['metrics'] for v in values])} for name,values in groups.items()]
            grouped.sort(key=lambda g:(g['metrics'].get(settings.metric) is not None,g['metrics'].get(settings.metric) or 0),reverse=True)
            chosen=settings.compare or [g['name'] for g in grouped[:4]]
            def bucket(item):
                row=item['row']
                if row.start!=row.end:return row.start+' ~ '+row.end
                day=date.fromisoformat(row.start)
                if settings.grain=='month':return day.strftime('%Y-%m')
                if settings.grain=='week':return (day-timedelta(days=day.weekday())).isoformat()+' 周'
                return row.start
            trend_groups=defaultdict(list)
            for item in items:trend_groups[bucket(item)].append(item)
            timeline=[]
            for key,values in sorted(trend_groups.items()):
                timeline.append({'period':key,'metrics':totals([v['metrics'] for v in values]),
                    'ad_rows':sum(v.get('ad_rows',0) for v in values),'ad_days':len(set().union(*(v.get('ad_dates',set()) for v in values))),
                    'cohorts':{name:totals([v['metrics'] for v in values if (v['dimensions'].get(settings.group_by) or '待确认 / 未匹配')==name]) for name in chosen}})
            links={}
            for item in items:
                dims=item['dimensions'];key=comparison_link_key(dims)
                option=links.setdefault(key,{'id':key,'name':dims.get('link_name') or dims.get('asin') or '未命名链接',
                    'sales':dims.get('sales',''),'account':dims.get('account',''),'marketplace':dims.get('marketplace',''),
                    'spus':set(),'sizes':set()})
                for field,target in [('spu','spus'),('size','sizes')]:
                    if dims.get(field):option[target].add(dims[field])
            link_options=[{**v,'spus':sorted(v['spus']),'sizes':sorted(v['sizes'])} for v in links.values()]
            link_options.sort(key=lambda v:(v['sales'],v['account'],v['name'],v['id']))
            return {'kind':settings.kind,'currency':settings.currency,'rows':len(items),'totals':totals([v['metrics'] for v in items]),
                    'links':link_options,
                    'groups':grouped[:1000],'group_count':len(grouped),'trend':timeline,'cohorts':chosen,
                    'matches':dict(Counter(v['attr']['status'] for v in items)),'excluded':dict(excluded),'warnings':warnings,
                    'imports':[serialize_report(b,who) for b in active.values()],
                    'period':{'start':min((v['row'].start for v in items),default=''),'end':max((v['row'].end for v in items),default='')}}

    def comparison_query(settings,scope='visible',sales='',side=None,select_links=True):
        # A seller's uploader, department and link identifiers must not constrain the other seller.
        allowed={'marketplace','product_type','series','branch','spu','size'}
        if set(settings.filters)-allowed:
            raise HTTPException(422,'销售对比仅支持站点和产品规格筛选。')
        filters={k:v for k,v in settings.filters.items() if v}
        if side:
            side_filters=getattr(settings,side+'_filters')
            if set(side_filters)-set(GROUPS)-{'sales'} or 'sales' in side_filters:
                raise HTTPException(422,'请选择有效的本方或对方筛选维度。')
            filters.update({k:v for k,v in side_filters.items() if v})
        if sales:filters['sales']=sales
        return AnalyzeInput(scope=scope,kind='business',start=settings.start,end=settings.end,
                            currency=settings.currency,filters=filters,group_by='sales',
                            link_keys=getattr(settings,side+'_links') if side and select_links else [])

    @router.post('/period-comparison/options')
    def period_comparison_options(settings:PeriodComparisonInput,request:Request):
        accessible=dimension_options(comparison_query(settings),request)['fields'].get('sales',[])
        own=dimension_options(comparison_query(settings,'mine'),request)['fields'].get('sales',[])
        return {'sales':accessible,'own_sales':own}

    @router.post('/period-comparison/links')
    def period_comparison_links(settings:PeriodComparisonInput,request:Request):
        base_query=comparison_query(settings,'visible' if settings.base_sales else 'mine',settings.base_sales,'base',False)
        peer_query=comparison_query(settings,sales=settings.peer_sales,side='peer',select_links=False)
        return {'base':analyze(base_query,request)['links'],
                'peer':analyze(peer_query,request)['links'] if settings.peer_sales else [],
                'base_fields':dimension_options(base_query,request)['fields'],
                'peer_fields':dimension_options(peer_query,request)['fields'] if settings.peer_sales else {}}

    @router.post('/period-comparison')
    def period_comparison(settings:PeriodComparisonInput,request:Request):
        if settings.base_sales and settings.base_sales==settings.peer_sales:
            raise HTTPException(422,'请选择不同的销售进行对比。')
        peer_query=comparison_query(settings,sales=settings.peer_sales,side='peer')
        base=analyze(comparison_query(settings,'visible' if settings.base_sales else 'mine',settings.base_sales,'base'),request)
        peer=analyze(peer_query,request) if settings.peer_sales else None
        base_periods={v['period']:v for v in base['trend']}
        peer_periods={v['period']:v for v in peer['trend']} if peer else {}
        overlap=bool(peer and {v['id'] for v in base['links']} & {v['id'] for v in peer['links']})
        return {'base':{'name':settings.base_sales or '我的数据（本人上传）','sales':settings.base_sales,'data':base},
                'peer':{'name':settings.peer_sales,'sales':settings.peer_sales,'data':peer} if peer else None,
                'overlap':overlap,
                'periods':[{'period':key,'base':base_periods.get(key),'peer':peer_periods.get(key),
                            'comparable':key in base_periods and key in peer_periods and not overlap}
                           for key in sorted(base_periods.keys()|peer_periods.keys(),reverse=True)]}

    @router.get('/comparison-presets')
    def comparison_presets(request:Request):
        who=user(request)
        with Session(engine) as session:
            return [{'id':p.id,'name':p.name,'settings':json.loads(p.settings)} for p in session.scalars(
                select(SalesComparisonPreset).where(SalesComparisonPreset.owner_id==who['id']).order_by(SalesComparisonPreset.created_at.desc()))]

    @router.post('/comparison-presets')
    def save_comparison_preset(body:ComparisonPresetInput,request:Request):
        who=user(request)
        if not body.name.strip():raise HTTPException(422,'请输入对比方案名称。')
        # Validate dimensions now; data visibility is always reevaluated when running the saved query.
        for side in ('base','peer'):comparison_query(body.settings,side=side)
        with Session(engine) as session,session.begin():
            count=session.scalar(select(func.count()).select_from(SalesComparisonPreset).where(SalesComparisonPreset.owner_id==who['id']))
            if count>=100:raise HTTPException(422,'最多保存 100 个对比方案，请先删除旧方案。')
            row=SalesComparisonPreset(id=str(uuid4()),owner_id=who['id'],name=body.name.strip(),
                                      settings=dumps(body.settings.model_dump()),created_at=now())
            session.add(row)
            return {'id':row.id,'name':row.name,'settings':body.settings.model_dump()}

    @router.delete('/comparison-presets/{identifier}')
    def delete_comparison_preset(identifier:UUID,request:Request):
        who=user(request)
        with Session(engine) as session,session.begin():
            row=session.get(SalesComparisonPreset,str(identifier))
            if not row or row.owner_id!=who['id']:raise HTTPException(404,'对比方案不存在。')
            session.delete(row)
            return {'deleted':True}

    return router
