"""Team material master data; no sales measures or attribution guesses."""
import hashlib
import io
import json
import posixpath
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Integer, String, Text, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database import Base

# Ordered fields also define the editor and the import mapping UI.
SCHEMAS = {
    'links': ('链接对应关系', [('department','部门'),('platform','平台'),('marketplace','站点'),('account','账号'),('spu','spu料号'),('sku','sku'),('seller_sku','online_sku'),('asin','item ID'),('sales','销售'),('sales_key','匹配销售'),('team','团队'),('group','小组'),('link_name','匹配链接（若链接更改，需更新）'),('link_spus','链接包含的SPU')]),
    'products': ('产品料号', [('spu','SPU料号'),('series','产品系列'),('branch','细化分支'),('size','尺寸'),('product_type','产品类型'),('prefix','料号前缀'),('short_code','短码去零'),('short_unique','短码唯一性'),('same_code','同短码料号')]),
    'replacements': ('同等替换', [('old_spu','旧料号'),('second_spu','二次替换料号'),('third_spu','三次替换料号'),('old_status','旧料号状态'),('new_status','替换料号状态'),('retained','替换料号'),('new_date','新料号上架时间'),('old_date','旧料号上架时间'),('date_source','对应取上架时间旧料号'),('added','对应关系添加时间')]),
    'bundles': ('组合 SKU', [('bundle_sku','组合SKU'),('component_sku','sku料号'),('package','次包裹')]),
    'sales': ('销售归属', [('sales_key','销售字段'),('sales','销售姓名'),('pinyin','拼音全拼'),('initials','拼音首字母'),('department','部门'),('team','团队'),('group','小组'),('note','识别备注')]),
    'aliases': ('销售别名', [('alias','别名/缩写'),('sales','销售姓名'),('department','部门'),('team','团队'),('group','小组'),('conflict','是否冲突'),('candidates','同别名销售'),('source','来源')]),
    'rules': ('识别规则', [('rule','规则项'),('description','说明')]),
    'examples': ('识别示例', [('activity','广告活动名称'),('department','识别部门'),('sales','识别销售'),('spu','识别料号'),('match','料号命中方式'),('note','备注')]),
}
ALIASES = {'spu':['料号','SPU'], 'sku':['内部SKU'], 'seller_sku':['Seller SKU','seller_sku'],
           'asin':['ASIN'], 'link_name':['链接','链接名称','匹配链接'], 'sales_key':['“销售-"&姓名'],
           'sales':['负责人','业务员'], 'department':['所属部门'], 'component_sku':['组件SKU']}
ALIASES.update({'series':['系列','所属系列'], 'branch':['子系列','产品分支'],
                'size':['规格尺寸','产品尺寸'], 'product_type':['产品类别'],
                'bundle_sku':['组合 SKU','组合料号'], 'account':['店铺账号'],
                'marketplace':['国家站点'], 'team':['所属团队'], 'group':['所属小组']})
REQUIRED = {'links':['department','account','marketplace','asin','seller_sku'], 'products':['spu'],
            'replacements':['old_spu'], 'bundles':['bundle_sku','component_sku'], 'sales':['sales_key'],
            'aliases':['alias','sales'], 'rules':['rule'], 'examples':['activity']}


def now(): return datetime.now(timezone.utc).isoformat()
def dumps(value): return json.dumps(value, ensure_ascii=False, sort_keys=True)
def digest(value): return hashlib.sha256(dumps(value).encode()).hexdigest()
def norm(value): return re.sub(r'[\s_\-“”"（）()]', '', str(value)).casefold()


class MaterialRecord(Base):
    __tablename__ = 'material_records'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    department: Mapped[str] = mapped_column(String(80), index=True, default='')
    content: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    identity_key: Mapped[str] = mapped_column(String(64), unique=True)
    search_text: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class MaterialImport(Base):
    __tablename__ = 'material_imports'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))
    payload: Mapped[str] = mapped_column(Text)
    report: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(String(40))


class MaterialChange(Base):
    __tablename__ = 'material_changes'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(36), index=True)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(24))
    before: Mapped[str] = mapped_column(Text)
    after: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))


def excel_date_format(number, code):
    """Ignore colors, locales and escaped literals before recognizing date tokens."""
    if number in {*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)}:
        return True
    code = re.sub(r'"(?:[^"]|"")*"|\\.|_.|\*.', '', code)
    code = re.sub(r'\[([^\]]*)\]', lambda m: m[1] if re.fullmatch(r'[hms]+', m[1], re.I) else '', code)
    return bool(re.search(r'(?<![a-z])[ymdhs]+(?![a-z])', code, re.I))


def read_xlsx(raw):
    """Bounded XLSX value reader. Never executes formulas or external links."""
    ns = {'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if len(archive.infolist()) > 3000 or sum(i.file_size for i in archive.infolist()) > 60*1024*1024:
                raise ValueError('工作簿展开后过大。')
            strings = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                strings = [''.join(t.text or '' for t in n.findall('.//s:t',ns))
                           for n in ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('s:si',ns)]
            rels = {n.get('Id'):n.get('Target') for n in ET.fromstring(archive.read('xl/_rels/workbook.xml.rels')) if n.get('TargetMode') != 'External'}
            date_styles = set()
            if 'xl/styles.xml' in archive.namelist():
                styles=ET.fromstring(archive.read('xl/styles.xml'))
                formats={int(n.get('numFmtId')):n.get('formatCode','') for n in styles.findall('s:numFmts/s:numFmt',ns)}
                for index,style in enumerate(styles.findall('s:cellXfs/s:xf',ns)):
                    number=int(style.get('numFmtId','0'))
                    if excel_date_format(number, formats.get(number,'')): date_styles.add(index)
            properties=ET.fromstring(archive.read('xl/workbook.xml')).find('s:workbookPr',ns)
            base=datetime(1904,1,1) if properties is not None and properties.get('date1904') in ('1','true') else datetime(1899,12,30)
            sheets = []
            for sheet in ET.fromstring(archive.read('xl/workbook.xml')).findall('s:sheets/s:sheet',ns):
                target = rels[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
                path = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
                rows = []
                for row in ET.fromstring(archive.read(path)).findall('s:sheetData/s:row',ns):
                    values = {}
                    for cell in row.findall('s:c',ns):
                        letters = re.match(r'[A-Z]+',cell.get('r','A1')).group()
                        index = 0
                        for letter in letters: index = index*26+ord(letter)-64
                        if index > 200: raise ValueError('最多支持 200 列。')
                        val = cell.find('s:v',ns)
                        value = val.text if val is not None else ''
                        if cell.get('t') == 's': value = strings[int(value)] if value else ''
                        if cell.get('t') == 'inlineStr': value = ''.join(t.text or '' for t in cell.findall('.//s:t',ns))
                        if value and cell.get('t') not in ('s','inlineStr','str') and int(cell.get('s','0')) in date_styles:
                            try: value=(base+timedelta(days=float(value))).isoformat(sep=' ')
                            except (ValueError,OverflowError): pass
                        values[index-1] = value or ''
                    if any(values.values()): rows.append({'row':int(row.get('r','1')),'values':[values.get(i,'') for i in range(max(values)+1)]})
                    if len(rows)>20001: raise ValueError('单页最多支持 20,000 行。')
                if rows:
                    headers = rows[0]['values']
                    sheets.append({'name':sheet.get('name'), 'headers':headers, 'rows':rows[1:]})
            return sheets
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError, TypeError) as exc:
        raise HTTPException(422,'无法读取 XLSX；请检查文件格式、列数及行数。') from exc


def detect(sheet):
    headers = set(sheet['headers'])
    if '组合SKU' in headers: return 'bundles'
    if '旧料号' in headers: return 'replacements'
    if 'online_sku' in headers or 'Seller SKU' in headers: return 'links'
    if '别名/缩写' in headers: return 'aliases'
    if '规则项' in headers: return 'rules'
    if '广告活动名称' in headers: return 'examples'
    if 'SPU料号' in headers: return 'products'
    if '部门' in headers and ('小组' in headers or '销售字段' in headers): return 'sales'
    candidates = []
    for kind in SCHEMAS:
        mapping = mapping_for(kind,sheet['headers'])
        score = sum(index>=0 for index in mapping.values())
        if score>=2 and all(mapping.get(key,-1)>=0 for key in REQUIRED[kind]):
            candidates.append((score,kind))
    candidates.sort(reverse=True)
    if candidates and (len(candidates)==1 or candidates[0][0]>candidates[1][0]): return candidates[0][1]
    return ''  # Ties stay unclassified for human confirmation.


def mapping_for(kind, headers):
    mapping = {field:next((i for i,h in enumerate(headers) if norm(h) in {norm(label),norm(field),*(norm(a) for a in ALIASES.get(field,[]))}),-1)
               for field,label in SCHEMAS[kind][1]}
    if kind == 'links':
        # online_sku is the source of Seller SKU, even when another alias precedes it.
        online = next((i for i,h in enumerate(headers) if norm(h)=='onlinesku'),None)
        if online is not None: mapping['seller_sku'] = online
    return mapping


def prepare_sheet(sheet, kind, mapping, department):
    result = []
    for row in sheet['rows']:
        values = row['values']
        data = {field:str(values[index]).strip() if 0<=index<len(values) else '' for field,index in mapping.items()}
        if not any(data.values()): continue
        if kind == 'links' and department:
            expected = '销售'+department+'部'
            if data.get('department') and data['department'] != expected:
                raise HTTPException(422,'所选部门与报表部门不一致，请先检查部门。')
            data['department'] = expected
        result.append({'data':data,'source':{'sheet':sheet['name'],'row':row['row'],
            'raw': [{'column':i+1,'header':h,'value':values[i] if i<len(values) else ''} for i,h in enumerate(sheet['headers'])]}})
    return result


def view(row):
    return {'id':row.id,'kind':row.kind,'data':json.loads(row.content),'active':row.active,
            'deleted':row.deleted,'revision':row.revision,'source':json.loads(row.source),'updated_at':row.updated_at}


DIMENSIONS = ('series', 'branch', 'size', 'product_type')


def product_index(session):
    """Resolve current master data without copying classifications onto link facts."""
    products, bundles = {}, {}
    rows = session.scalars(select(MaterialRecord).where(
        MaterialRecord.kind.in_(['products', 'bundles']),
        MaterialRecord.deleted == False, MaterialRecord.active == True))
    for row in rows:
        data = json.loads(row.content)
        if row.kind == 'products':
            products.setdefault(data['spu'].upper(), []).append(view(row))
        else:
            bundles.setdefault(data['bundle_sku'].upper(), []).append(view(row))
    return products, bundles


def related_products(row, index):
    products, bundles = index
    result = view(row)
    data = result['data']
    relations = []
    # The row's SPU is authoritative. Group-level link_spus never expands a fact.
    spu = data.get('spu', '').strip().upper()
    if spu:
        relations = [{'product':p, 'via':'spu', 'component_sku':'', 'bundle_id':''}
                     for p in products.get(spu, [])]
    else:
        keys = [data.get('sku', ''), data.get('seller_sku', '')] if row.kind == 'links' else [data.get('bundle_sku', '')]
        seen = set()
        for key in keys:
            matches = bundles.get(key.upper(), [])
            if not matches and row.kind == 'links':
                matches = [b for group in bundles.values() for b in group
                           if b['data']['component_sku'].upper() == key.upper()]
            for bundle in matches:
                if row.kind == 'bundles' and bundle['id'] != row.id: continue
                if bundle['id'] in seen: continue
                seen.add(bundle['id'])
                component = bundle['data']['component_sku']
                candidates = products.get(component.split('_')[0].upper(), [])
                relations.append({'via':'bundle', 'component_sku':component,
                                  'bundle_id':bundle['id'], 'bundle_source':bundle['source'],
                                  'products':candidates})
    # Flatten candidate products but retain each explicit component edge, including unresolved edges.
    edges = []
    for relation in relations:
        if relation['via'] == 'spu': edges.append(relation)
        else:
            for product in relation['products'] or [None]:
                edges.append({k:v for k,v in relation.items() if k != 'products'} | {'product':product})
    result['product_relations'] = edges
    result['dimensions'] = {field:sorted({edge['product']['data'].get(field, '') for edge in edges
                                        if edge['product'] and edge['product']['data'].get(field)})
                            for field in DIMENSIONS}
    if not edges: status = 'unmatched'
    elif any(edge['via']=='bundle' for edge in edges): status = 'bundle'
    else: status = 'multiple' if len(edges)>1 else 'matched'
    result['product_match'] = status
    return result


def validated(kind, data):
    if kind not in SCHEMAS: raise HTTPException(422,'未知关系类型。')
    allowed = {k for k,_ in SCHEMAS[kind][1]}
    if set(data)-allowed: raise HTTPException(422,'存在未知字段。')
    result = {k:str(data.get(k,'')).strip() for k in allowed}
    if any(len(v)>4000 for v in result.values()): raise HTTPException(422,'字段最多 4,000 字。')
    if any(not result.get(k) for k in REQUIRED[kind]): raise HTTPException(422,'请填写必填字段：'+','.join(REQUIRED[kind]))
    if kind == 'links':
        result['marketplace'] = result['marketplace'].upper()
        result['asin'] = result['asin'].upper()
        if result.get('platform','').lower() == 'amazon' and not re.fullmatch('[A-Z0-9]{10}',result['asin']):
            raise HTTPException(422,'Amazon ASIN 应为 10 位字母或数字。')
    return result


def apply_values(row, data):
    row.content = dumps(data)
    row.department = data.get('department','')
    row.search_text = '\n'.join(data.values()).lower()
    row.fingerprint = digest([row.kind,data])
    row.identity_key = identity_key(row.kind,data)
    row.updated_at = now()


def identity_key(kind,data):
    if kind=='products': return digest([kind,data.get('spu','').upper(),data.get('size','')])
    if kind=='sales': return digest([kind,data.get('sales_key',''),data.get('department','')])
    return digest([kind,data])


def audit(session, row, actor, action, before):
    session.add(MaterialChange(id=str(uuid4()),record_id=row.id,actor=actor,action=action,
        before=dumps(before),after=dumps(view(row)),created_at=now()))


class RecordInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    data: dict[str,str]
    active: bool = True
    revision: int = Field(default=1,ge=1)


class SheetInput(BaseModel):
    name: str
    kind: str
    mapping: dict[str,int]


class ConfirmInput(BaseModel):
    sheets: list[SheetInput]
    department: str = Field(default='',pattern=r'^(143|144|)$')


class BulkInput(BaseModel):
    ids: list[UUID] = Field(min_length=1,max_length=200)
    action: str = Field(pattern=r'^(delete|restore)$')


class EditTarget(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    revision: int = Field(ge=1)


class BulkEditInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: str
    records: list[EditTarget] = Field(min_length=1,max_length=200)
    data: dict[str,str] = Field(min_length=1)


def build_material_router(engine, directory):
    router = APIRouter(prefix='/api/material-registry',tags=['material-registry'])
    root = Path(directory)/'material-imports'

    def require_db():
        if engine is None: raise HTTPException(503,'料号管理需要数据库。')

    def actor(request, write=False,add=False):
        require_db()
        user = request.state.user
        return (user or {}).get('username','本地用户')

    def get_record(session, identifier):
        row = session.get(MaterialRecord,str(identifier))
        if row is None: raise HTTPException(404,'记录不存在。')
        return row

    @router.get('/schema')
    def schema(request:Request):
        return {'kinds':{key:{'label':title,'fields':[{'key':k,'label':label,'required':k in REQUIRED[key]} for k,label in fields]} for key,(title,fields) in SCHEMAS.items()},
                'can_create':True,'can_import':True,'can_edit':True}

    @router.get('/records')
    def records(kind:str='links', q:str=Query('',max_length=200), department:str='', deleted:bool=False,spu:str=Query('',max_length=200),
                series:str='', branch:str='', size:str='', product_type:str='', product_match:str='',
                page:int=Query(1,ge=1), limit:int=Query(40,ge=1,le=100)):
        require_db()
        if kind not in SCHEMAS: raise HTTPException(422,'未知关系类型。')
        query = select(MaterialRecord).where(MaterialRecord.kind==kind,MaterialRecord.deleted==deleted)
        if department: query = query.where(MaterialRecord.department==department)
        if q: query = query.where(MaterialRecord.search_text.contains(q.strip().lower(),autoescape=True))
        with Session(engine) as session:
            if kind in ('links', 'bundles') or spu:
                index = product_index(session)
                filters = {k:v for k,v in dict(series=series,branch=branch,size=size,product_type=product_type).items() if v}
                items = []
                for row in session.scalars(query.order_by(MaterialRecord.created_at,MaterialRecord.id)):
                    if spu and json.loads(row.content).get('spu','').upper()!=spu.strip().upper():continue
                    item = related_products(row,index) if kind in ('links','bundles') else view(row)
                    if product_match and item['product_match'] != product_match: continue
                    # All dimensions must belong to the same product candidate.
                    if filters and not any(edge['product'] and all(edge['product']['data'].get(k)==v for k,v in filters.items())
                                           for edge in item['product_relations']): continue
                    items.append(item)
                return {'items':items[(page-1)*limit:page*limit], 'total':len(items), 'page':page}
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            items = session.scalars(query.order_by(MaterialRecord.created_at,MaterialRecord.id).offset((page-1)*limit).limit(limit))
            return {'items':[view(r) for r in items],'total':total,'page':page}

    @router.get('/dimensions')
    def dimensions():
        require_db()
        with Session(engine) as session:
            products, _ = product_index(session)
            return {field:sorted({p['data'][field] for variants in products.values() for p in variants if p['data'].get(field)})
                    for field in DIMENSIONS}

    @router.get('/templates/{kind}')
    def template(kind:str):
        if kind not in SCHEMAS: raise HTTPException(422,'未知关系类型。')
        path = Path(__file__).resolve().parents[1]/'templates'/'material-registry'/(kind+'.xlsx')
        if not path.is_file(): raise HTTPException(503,'模板暂不可用，请联系管理员。')
        return FileResponse(path,filename=SCHEMAS[kind][0]+'-导入模板.xlsx',
                            media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @router.get('/counts')
    def counts():
        require_db()
        with Session(engine) as session:
            rows = session.execute(select(MaterialRecord.kind,MaterialRecord.department,func.count()).where(MaterialRecord.deleted==False).group_by(MaterialRecord.kind,MaterialRecord.department))
            return [{'kind':k,'department':d,'count':n} for k,d,n in rows]

    @router.post('/records/{kind}',status_code=201)
    def create(kind:str,body:RecordInput,request:Request):
        name = actor(request,True,add=True)
        data = validated(kind,body.data)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            row = MaterialRecord(id=str(uuid4()),kind=kind,active=body.active,deleted=False,revision=1,source='{}',created_at=now())
            apply_values(row,data); session.add(row); audit(session,row,name,'create',{})
            try:
                from app.sales_registry_sync import sync_material_changes
                sync_material_changes(session,name,[kind])
                session.commit()
            except IntegrityError: raise HTTPException(409,'完全相同的对应关系已存在（也可能在回收站）。')
            return view(row)

    @router.put('/records/{identifier}')
    def edit(identifier:UUID,body:RecordInput,request:Request):
        name = actor(request,True)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            row = session.scalar(select(MaterialRecord).where(MaterialRecord.id==str(identifier)).with_for_update())
            if row is None: raise HTTPException(404,'记录不存在。')
            if row.revision != body.revision: raise HTTPException(409,'记录已被其他人修改，请刷新后重试。')
            if row.deleted: raise HTTPException(409,'请先从回收站恢复。')
            before = view(row); apply_values(row,validated(row.kind,body.data)); row.active=body.active; row.revision+=1
            audit(session,row,name,'edit',before)
            try:
                from app.sales_registry_sync import sync_material_changes
                sync_material_changes(session,name,[row.kind])
                session.commit()
            except IntegrityError: raise HTTPException(409,'完全相同的对应关系已存在。')
            return view(row)

    @router.post('/bulk-edit')
    def bulk_edit(body:BulkEditInput,request:Request):
        name = actor(request,True)
        if body.kind not in SCHEMAS or set(body.data)-{k for k,_ in SCHEMAS[body.kind][1]}:
            raise HTTPException(422,'关系类型或更正字段无效。')
        revisions = {str(r.id):r.revision for r in body.records}
        if len(revisions)!=len(body.records):raise HTTPException(422,'同一记录不能重复选择。')
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution,sync_material_changes
            lock_attribution(session)
            rows = list(session.scalars(select(MaterialRecord).where(MaterialRecord.id.in_(revisions)).order_by(MaterialRecord.id).with_for_update()))
            if len(rows)!=len(revisions):raise HTTPException(404,'部分记录不存在，本次未修改。')
            updates = []
            for row in rows:
                if row.kind!=body.kind or row.deleted or row.revision!=revisions[row.id]:
                    raise HTTPException(409,'部分记录类型不符、已删除或已被修改，请刷新后重试。')
                after = validated(row.kind,json.loads(row.content)|body.data)
                if after!=json.loads(row.content):updates.append((row,after))
            try:
                for row,after in updates:
                    before=view(row);apply_values(row,after);row.revision+=1
                    audit(session,row,name,'edit',before)
                if updates:sync_material_changes(session,name,[body.kind])
                session.commit()
            except IntegrityError:raise HTTPException(409,'更正后存在重复关系，本次未保存任何更正。')
            return {'updated':len(updates),'skipped':len(rows)-len(updates)}

    @router.post('/bulk')
    def bulk(body:BulkInput,request:Request):
        name = actor(request,True)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            rows = list(session.scalars(select(MaterialRecord).where(MaterialRecord.id.in_([str(i) for i in body.ids])).with_for_update()))
            if len(rows)!=len(set(body.ids)): raise HTTPException(404,'部分记录不存在，未修改。')
            for row in rows:
                before=view(row); row.deleted=body.action=='delete'; row.revision+=1; row.updated_at=now()
                audit(session,row,name,body.action,before)
            from app.sales_registry_sync import sync_material_changes
            sync_material_changes(session,name,[r.kind for r in rows])
            session.commit()
        return {'updated':len(rows)}

    @router.get('/records/{identifier}/history')
    def history(identifier:UUID):
        require_db()
        with Session(engine) as session:
            get_record(session,identifier)
            return [{'actor':r.actor,'action':r.action,'before':json.loads(r.before),'after':json.loads(r.after),'created_at':r.created_at}
                    for r in session.scalars(select(MaterialChange).where(MaterialChange.record_id==str(identifier)).order_by(MaterialChange.created_at.desc()).limit(100))]

    @router.post('/imports/preview')
    async def preview(request:Request,file:UploadFile=File(...),department:str=Form('')):
        name = actor(request,True,add=True)
        raw = await file.read(10*1024*1024+1)
        if len(raw)>10*1024*1024: raise HTTPException(413,'文件最多 10 MB。')
        if not (file.filename or '').lower().endswith('.xlsx'): raise HTTPException(422,'请上传 XLSX 文件。')
        if department not in ('','143','144'): raise HTTPException(422,'请选择正确部门。')
        sheets = read_xlsx(raw)
        identifier = str(uuid4()); root.mkdir(parents=True,exist_ok=True)
        (root/(identifier+'.xlsx')).write_bytes(raw)
        with Session(engine) as session:
            previous = session.scalar(select(MaterialImport).where(MaterialImport.file_hash==hashlib.sha256(raw).hexdigest(),MaterialImport.status=='committed'))
            session.add(MaterialImport(id=identifier,filename=Path(file.filename.replace('\\','/')).name[:255],file_hash=hashlib.sha256(raw).hexdigest(),actor=name,status='preview',payload=dumps(sheets),created_at=now()))
            session.commit()
        return {'id':identifier,'filename':file.filename,'already_imported':bool(previous),'department':department,
                'sheets':[{'name':s['name'],'headers':s['headers'],'count':len(s['rows']),'kind':detect(s),
                           'mappings':{kind:mapping_for(kind,s['headers']) for kind in SCHEMAS},
                           'mapping':mapping_for(detect(s),s['headers']) if detect(s) else {},'sample':[r['values'] for r in s['rows'][:3]]} for s in sheets]}

    @router.post('/imports/{identifier}/confirm')
    def confirm(identifier:UUID,body:ConfirmInput,request:Request):
        name = actor(request,True,add=True)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            batch = session.scalar(select(MaterialImport).where(MaterialImport.id==str(identifier)).with_for_update())
            if batch is None: raise HTTPException(404,'导入批次不存在。')
            if batch.status=='committed': return json.loads(batch.report)
            if batch.status=='corrected':raise HTTPException(409,'此批次已用于更正，请重新上传普通导入文件。')
            source = {s['name']:s for s in json.loads(batch.payload)}
            report = {'inserted':0,'enriched':0,'duplicates':0,'invalid':0,'errors':[]}
            fingerprints = set(session.scalars(select(MaterialRecord.fingerprint)))
            identities = {r.identity_key:r for r in session.scalars(select(MaterialRecord).where(MaterialRecord.kind.in_(['products','sales'])))}
            for selection in body.sheets:
                if not selection.kind: continue
                if selection.kind not in SCHEMAS or selection.name not in source: raise HTTPException(422,'导入工作表配置无效。')
                allowed = {k for k,_ in SCHEMAS[selection.kind][1]}
                if set(selection.mapping)-allowed or any(i < -1 or i>=len(source[selection.name]['headers']) for i in selection.mapping.values()):
                    raise HTTPException(422,'列映射无效。')
                for item in prepare_sheet(source[selection.name],selection.kind,selection.mapping,body.department):
                    try: data=validated(selection.kind,item['data'])
                    except HTTPException as error:
                        report['invalid']+=1
                        if len(report['errors'])<50: report['errors'].append({'sheet':selection.name,'row':item['source']['row'],'message':error.detail})
                        continue
                    fingerprint = digest([selection.kind,data])
                    if fingerprint in fingerprints: report['duplicates']+=1; continue
                    previous = identities.get(identity_key(selection.kind,data))
                    if previous:
                        old = json.loads(previous.content)
                        conflicts = [k for k,v in data.items() if v and old.get(k) and v!=old[k]]
                        if previous.deleted or conflicts:
                            report['invalid']+=1
                            if len(report['errors'])<50: report['errors'].append({'sheet':selection.name,'row':item['source']['row'],'message':'已在回收站，请先恢复。' if previous.deleted else '同一对象字段冲突，未覆盖：'+','.join(conflicts)})
                            continue
                        merged = {k:data.get(k) or v for k,v in old.items()}
                        if merged==old: report['duplicates']+=1; continue
                        before=view(previous); fingerprints.discard(previous.fingerprint)
                        apply_values(previous,merged); fingerprints.add(previous.fingerprint)
                        original_source=json.loads(previous.source)
                        original_source.setdefault('enrichments',[]).append(item['source']|{'filename':batch.filename,'import_id':batch.id})
                        previous.source=dumps(original_source)
                        previous.revision+=1; audit(session,previous,name,'enrich',before)
                        report['enriched']+=1
                        continue
                    fingerprints.add(fingerprint)
                    row = MaterialRecord(id=str(uuid4()),kind=selection.kind,active=True,deleted=False,revision=1,
                        source=dumps(item['source']|{'filename':batch.filename,'import_id':batch.id}),created_at=now())
                    apply_values(row,data); session.add(row); audit(session,row,name,'import',{}); report['inserted']+=1
                    if selection.kind in ('products','sales'): identities[row.identity_key]=row
            batch.status='committed'; batch.report=dumps(report)
            try:
                from app.sales_registry_sync import sync_material_changes
                if report['inserted'] or report['enriched']:
                    sync_material_changes(session,name,[s.kind for s in body.sheets])
                session.commit()
            except IntegrityError: raise HTTPException(409,'其他用户同时导入了相同记录，请重新确认。')
            return report

    @router.get('/imports')
    def imports():
        require_db()
        with Session(engine) as session:
            return [{'id':r.id,'filename':r.filename,'actor':r.actor,'status':r.status,'created_at':r.created_at,'report':json.loads(r.report)}
                    for r in session.scalars(select(MaterialImport).order_by(MaterialImport.created_at.desc()).limit(100))]

    @router.get('/imports/{identifier}/file')
    def download(identifier:UUID,request:Request):
        actor(request,True)
        with Session(engine) as session:
            batch=session.get(MaterialImport,str(identifier))
            if batch is None: raise HTTPException(404,'导入批次不存在。')
            path=root/(str(identifier)+'.xlsx')
            if not path.is_file(): raise HTTPException(404,'原文件不可用。')
            return FileResponse(path,filename=batch.filename)

    from app.material_corrections import attach_correction_routes
    attach_correction_routes(router,engine,actor)
    return router
