import io
import zipfile
from xml.sax.saxutils import escape

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.material_registry import MaterialRecord, read_xlsx
from test_auth import accounts, member


def workbook(headers, rows, name='数据'):
    result=io.BytesIO()
    def column(n):
        value=''
        while n:
            n,rem=divmod(n-1,26); value=chr(65+rem)+value
        return value
    with zipfile.ZipFile(result,'w') as archive:
        archive.writestr('xl/workbook.xml',f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{name}" sheetId="1" r:id="r1"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
        table=[]
        for i,row in enumerate([headers,*rows],1):
            cells=''.join(f'<c r="{column(j)}{i}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>' for j,v in enumerate(row,1))
            table.append(f'<row r="{i}">{cells}</row>')
        archive.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(table)+'</sheetData></worksheet>')
    return result.getvalue()


def upload(client,headers,rows):
    response=client.post('/api/material-registry/imports/preview',files={'file':('sample.xlsx',workbook(headers,rows),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})
    assert response.status_code==200,response.text
    return response.json()


def confirm(client,preview,**kwargs):
    return client.post('/api/material-registry/imports/'+preview['id']+'/confirm',json={'department':'','sheets':[{k:s[k] for k in ('name','kind','mapping')} for s in preview['sheets']],**kwargs})


def records(client,kind='products',**kwargs):
    return client.get('/api/material-registry/records',params={'kind':kind,**kwargs}).json()


def test_shared_member_write_revision_and_recycle(accounts):
    admin,app,engine,_=accounts
    base='/api/material-registry'
    created=admin.post(base+'/records/products',json={'data':{'spu':'SPC000108','series':'插管蓬'}})
    assert created.status_code==201,created.text
    row=created.json()
    other,_=member(accounts)
    assert records(other)['total']==1
    schema=other.get(base+'/schema').json()
    assert schema['can_create'] and schema['can_import'] and schema['can_edit']
    added=other.post(base+'/records/products',json={'data':{'spu':'X'}})
    assert added.status_code==201
    assert other.put(base+'/records/'+added.json()['id'],json={'data':{'spu':'Y'},'revision':1}).status_code==200
    assert other.post(base+'/bulk',json={'ids':[added.json()['id']],'action':'delete'}).status_code==200
    assert other.post(base+'/bulk',json={'ids':[added.json()['id']],'action':'restore'}).status_code==200
    imported=upload(other,['SPU料号','尺寸'],[['MEMBER-SPU','2x3']])
    assert confirm(other,imported).json()['inserted']==1
    assert records(admin)['total']==3
    assert TestClient(app).get(base+'/records').status_code==401
    assert admin.post(base+'/records/products',json={'data':{'spu':'SPC000108'}}).status_code==409
    response=admin.put(base+'/records/'+row['id'],json={'data':{'spu':'SPC000108','size':'3x6'},'revision':1})
    assert response.status_code==200
    assert admin.put(base+'/records/'+row['id'],json={'data':{'spu':'SPC000108'},'revision':1}).status_code==409
    assert admin.post(base+'/bulk',json={'ids':[row['id']],'action':'delete'}).status_code==200
    assert records(admin)['total']==2 and records(admin,deleted=True)['total']==1
    assert admin.post(base+'/bulk',json={'ids':[row['id']],'action':'restore'}).status_code==200
    assert records(admin)['total']==3
    assert len(admin.get(base+'/records/'+row['id']+'/history').json())==4
    assert admin.post(base+'/records/products',json={'data':{'spu':'evil'}},headers={'Origin':'https://untrusted.invalid'}).status_code==403


def test_import_idempotency_enrichment_conflict_and_original(accounts):
    admin,_,_,_=accounts
    first=upload(admin,['SPU料号','产品系列','未知列','尺寸'],[['SPC000108','插管蓬','保留此值','3x6']])
    result=confirm(admin,first).json()
    assert result['inserted']==1
    assert confirm(admin,first).json()==result
    second=upload(admin,['SPU料号','产品系列','尺寸','短码去零'],[['SPC000108','插管蓬','3x6','108']])
    assert confirm(admin,second).json()['enriched']==1
    assert records(admin)['total']==1
    row=records(admin)['items'][0]
    assert row['data']['size']=='3x6' and row['source']['raw'][2]['value']=='保留此值'
    assert row['source']['enrichments'][0]['import_id']==second['id']
    conflict=upload(admin,['SPU料号','产品系列','尺寸'],[['SPC000108','不同系列','3x6']])
    report=confirm(admin,conflict).json()
    assert report['invalid']==1 and report['inserted']==0
    assert records(admin)['items'][0]['data']['series']=='插管蓬'
    saved=admin.get('/api/material-registry/imports/'+first['id']+'/file').content
    assert read_xlsx(saved)[0]['rows'][0]['values'][2]=='保留此值'
    variant=upload(admin,['SPU料号','产品系列','尺寸'],[['SPC000108','插管蓬','3x9']])
    assert confirm(admin,variant).json()['inserted']==1
    assert records(admin)['total']==2


def test_same_asin_distinct_skus_accounts_departments_and_literal_search(accounts):
    admin,_,_,_=accounts
    headers=['部门','平台','站点','账号','spu料号','sku','online_sku','item ID','匹配链接']
    rows=[['销售143部','Amazon','US','AM01','SPC000108','SPC000108_M','A%1','B000000001','主链接'],
          ['销售144部','Amazon','US','AM01','SPC000108','SPC000108_L','B_1','B000000001','竞对链接'],
          ['销售143部','Amazon','US','AM02','SPC000108','SPC000108_M','A2','B000000001','另一个账号']]
    preview=upload(admin,headers,[*rows,rows[0]])
    report=confirm(admin,preview).json()
    assert report['inserted']==3 and report['duplicates']==1
    assert records(admin,'links',department='销售143部')['total']==2
    assert records(admin,'links',q='%')['total']==1
    assert records(admin,'links',q='B000000001')['total']==3
    mismatch=upload(admin,headers,[rows[1]])
    assert confirm(admin,mismatch,department='143').status_code==422


def test_duplicate_headers_raw_rows_and_ambiguous_examples(accounts):
    admin,_,_,_=accounts
    preview=upload(admin,['sku料号','次包裹','组合SKU','sku料号'],[['SPC000042_BR_EU1','','CBC181704_BR','second-original']])
    assert confirm(admin,preview).json()['inserted']==1
    row=records(admin,'bundles')['items'][0]
    assert row['data']['component_sku']=='SPC000042_BR_EU1'
    assert row['source']['raw'][3]['value']=='second-original'
    example=upload(admin,['广告活动名称','识别料号'],[['SW-13-146-LXS-26','SPN000013']])
    assert example['sheets'][0]['kind']=='examples'
    assert confirm(admin,example).json()['inserted']==1
    assert records(admin,'products')['total']==0
    assert admin.post('/api/material-registry/imports/preview',files={'file':('wrong.xlsx',b'not-xlsx')}).status_code==422


def test_mapping_validation_and_failed_rows_kept(accounts):
    admin,_,_,_=accounts
    preview=upload(admin,['SPU料号','尺寸'],[['','3x6'],['SPC000108','3x6']])
    bad={'sheets':[{'name':'数据','kind':'products','mapping':{'spu':1000}}]}
    assert confirm(admin,preview,**bad).status_code==422
    report=confirm(admin,preview).json()
    assert report['invalid']==1 and report['inserted']==1
    assert report['errors'][0]['row']==2


def test_product_dimensions_keep_variants_and_refresh_from_master(accounts):
    admin,_,_,_=accounts
    base='/api/material-registry'
    def create(kind,data):
        response=admin.post(base+'/records/'+kind,json={'data':data})
        assert response.status_code==201,response.text
        return response.json()
    first=create('products',{'spu':'SPC001','series':'车棚','branch':'铁皮','size':'3x6','product_type':'棚'})
    create('products',{'spu':'SPC001','series':'车棚','branch':'布顶','size':'3x9','product_type':'棚'})
    create('products',{'spu':'SPC002','series':'凉亭','size':'3x3'})
    link={'department':'销售143部','account':'AM01','marketplace':'US','asin':'B000000001','seller_sku':'SKU_L','spu':'SPC001','link_spus':'SPC001,SPC002'}
    create('links',link)
    create('links',link|{'seller_sku':'SKU2','spu':'UNKNOWN'})
    result=records(admin,'links')
    assert result['total']==2
    matched=next(r for r in result['items'] if r['data']['spu']=='SPC001')
    assert matched['product_match']=='multiple'
    assert matched['dimensions']['size']==['3x6','3x9']
    assert matched['dimensions']['series']==['车棚']  # Not the group-level other SPU.
    assert records(admin,'links',branch='铁皮',size='3x9')['total']==0
    assert records(admin,'links',branch='铁皮',size='3x6',limit=1)['total']==1
    assert records(admin,'links',product_match='unmatched')['total']==1
    response=admin.put(base+'/records/'+first['id'],json={'data':first['data']|{'series':'新分类'},'revision':1})
    assert response.status_code==200
    assert records(admin,'links',series='新分类')['total']==1
    assert admin.post(base+'/bulk',json={'ids':[first['id']],'action':'delete'}).status_code==200
    assert records(admin,'links',series='新分类')['total']==0
    assert records(admin,'links',product_match='matched')['total']==1
    assert '新分类' not in admin.get(base+'/dimensions').json()['series']


def test_bundle_components_and_unresolved_classifications_preserve_link_count(accounts):
    admin,_,_,_=accounts
    base='/api/material-registry'
    for kind,data in [('products',{'spu':'SPC001','series':'车棚','size':'3x6'}),
                      ('products',{'spu':'OFF','series':'停用产品'}),
                      ('bundles',{'bundle_sku':'CBC001_BR','component_sku':'SPC001_BR_EU1'}),
                      ('bundles',{'bundle_sku':'CBC001_BR','component_sku':'MISSING_EU2'})]:
        assert admin.post(base+'/records/'+kind,json={'data':data,'active':data.get('spu')!='OFF'}).status_code==201
    link={'department':'销售144部','account':'A','marketplace':'US','asin':'B000000001','seller_sku':'CBC001_BR'}
    assert admin.post(base+'/records/links',json={'data':link}).status_code==201
    row=records(admin,'links')['items'][0]
    assert row['product_match']=='bundle' and len(row['product_relations'])==2
    assert sum(e['product'] is None for e in row['product_relations'])==1
    assert records(admin,'links',series='车棚')['total']==1
    assert records(admin,'links')['total']==1
    assert records(admin,'bundles',series='车棚')['total']==1  # Each row represents its own component edge.
    assert '停用产品' not in admin.get(base+'/dimensions').json()['series']


def test_templates_download_and_roundtrip_import(accounts):
    from app.material_registry import SCHEMAS, REQUIRED, mapping_for, detect
    admin,_,_,_=accounts
    for kind,(_,fields) in SCHEMAS.items():
        response=admin.get('/api/material-registry/templates/'+kind)
        assert response.status_code==200,response.text
        assert 'attachment' in response.headers['content-disposition']
        sheets=read_xlsx(response.content)
        data=sheets[0]
        assert data['headers']==[label for _,label in fields]
        assert data['rows']==[]
        assert detect(data)==kind
        assert all(mapping_for(kind,data['headers'])[key]>=0 for key in REQUIRED[kind])
        assert detect(sheets[1])==''  # Instructions never become business data.
    assert admin.get('/api/material-registry/templates/invalid').status_code==422
    preview=upload(admin,['spu','所属系列','产品分支','规格尺寸','产品类别'],[['TEST001','车棚','铁皮','3x6','棚']])
    assert preview['sheets'][0]['kind']=='products'
    assert confirm(admin,preview).json()['inserted']==1
    assert records(admin)['items'][0]['data']['branch']=='铁皮'


def test_online_sku_has_priority_over_other_seller_sku_headers(accounts):
    admin,_,_,_=accounts
    preview=upload(admin,['部门','平台','站点','账号','sku','Seller SKU','站点&账号&seller sku','online_sku','item ID'],
                   [['销售143部','Amazon','US','A','INTERNAL','OTHER','US&A&OTHER','ONLINE-EXACT','B000000001']])
    assert preview['sheets'][0]['mapping']['seller_sku']==7
    assert confirm(admin,preview).json()['inserted']==1
    row=records(admin,'links')['items'][0]
    assert row['data']['seller_sku']=='ONLINE-EXACT'
    assert row['data']['sku']=='INTERNAL'
