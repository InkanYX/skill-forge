import json
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.material_registry import MaterialRecord
from app.sales_analysis import SalesFact, SalesReport, totals, number, registry, match_fact
from test_auth import accounts, member
from test_material_registry import workbook

BASE='/api/sales-analysis'
HEADERS=['（父）ASIN','（子）ASIN','SKU','会话数 - 总计','页面浏览量 - 总计','已订购商品数量','已订购商品销售额','订单商品总数']
ROW=['PARENT1','B000000001','Online-M',10,20,2,'$100.10',2]
ADS=['日期','广告SKU','广告ASIN','广告活动名称','货币','国家/地区','展示量','点击量','花费','7天总销售额','7天总订单数(#)','7天总销售量(#)']
ADROW=['2026-11-03','Online-M','B000000001','AM-mpl-campaign','USD','美国',100,10,'5.10','40.20',2,2]


def link(client,**patch):
    data={'department':'销售143部','account':'AM01','marketplace':'US','asin':'B000000001','seller_sku':'Online-M','sku':'Internal-M','spu':'SPC000001','sales':'甲','link_name':'主链接',**patch}
    r=client.post('/api/material-registry/records/links',json={'data':data})
    assert r.status_code==201,r.text
    return r.json()


def preview(client,rows=None,ads=False):
    r=client.post(BASE+'/imports/preview',files={'file':('report.xlsx',workbook(ADS if ads else HEADERS,rows or ([ADROW] if ads else [ROW])))})
    assert r.status_code==200,r.text
    p=r.json();s=p['sheets'][0]
    settings={'sheet':s['sheet'],'kind':s['kind'],'account':'AM01','marketplace':'US','currency':'USD','start':'2026-11-01','end':'2026-11-07','mapping':s['mapping'],'shared':True}
    detected=client.post(BASE+'/imports/'+p['id']+'/sales-options',json=settings)
    assert detected.status_code==200,detected.text
    settings['selected_sales']=[o['name'] for o in detected.json()['options']]
    return p,settings


def commit(client,rows=None,ads=False,**changes):
    p,s=preview(client,rows,ads);s.update(changes)
    r=client.post(BASE+'/imports/'+p['id']+'/confirm',json=s)
    assert r.status_code==200,r.text
    return r.json()


def analyze(client,**patch):
    r=client.post(BASE+'/analyze',json={'kind':'business',**patch})
    assert r.status_code==200,r.text
    return r.json()


def test_decimal_ratios_not_average_and_missing_zero():
    r=totals([{'spend':'0.10','ad_sales':'0','clicks':'1','impressions':'10'},{'spend':'0.20','ad_sales':'1','clicks':'1','impressions':'90'}])
    assert r['spend']==0.3 and r['ctr']==0.02 and r['cpc']==0.15 and r['acos']==0.3
    assert totals([{'spend':'0','ad_sales':'0'}])['acos'] is None
    assert 'spend' not in totals([]) and totals([])['acos'] is None
    assert Decimal(number('$1,000.10','sales'))==Decimal('1000.10')
    with pytest.raises(ValueError):number('','spend')
    with pytest.raises(ValueError):number('1.5','clicks')


def test_explicit_period_parent_grain_currency_and_original(accounts):
    client,_,_,_=accounts;link(client)
    p,s=preview(client,[ROW,['PARENT2',*ROW[1:]]])
    assert p['sheets'][0]['suggested']['account']=='AM01'
    assert not p['sheets'][0]['suggested']['start']
    assert client.post(BASE+'/imports/'+p['id']+'/check',json={**s,'start':''}).status_code==422
    checked=client.post(BASE+'/imports/'+p['id']+'/check',json=s).json()
    assert checked['rows']==2 and checked['totals']['sales']==200.2
    result=client.post(BASE+'/imports/'+p['id']+'/confirm',json=s)
    assert result.status_code==200,result.text
    data=analyze(client)
    assert data['rows']==2 and data['totals']['sales']==200.2
    assert len(data['trend'])==1 and '~' in data['trend'][0]['period']
    assert analyze(client,currency='EUR')['rows']==0
    assert analyze(client,start='2026-11-02')['excluded']['partial_period']==2
    assert client.get(BASE+'/imports/'+p['id']+'/file').content[:2]==b'PK'


def test_version_duplicate_and_overlapping_periods(accounts):
    client,_,_,_=accounts;link(client)
    first=commit(client)
    raw=client.get(BASE+'/imports/'+first['id']+'/file').content
    p=client.post(BASE+'/imports/preview',files={'file':('report.xlsx',raw)}).json()
    s=p['sheets'][0]
    repeated=client.post(BASE+'/imports/'+p['id']+'/confirm',json={'sheet':s['sheet'],'kind':s['kind'],'account':'AM01','marketplace':'US','currency':'USD','start':'2026-11-01','end':'2026-11-07','mapping':s['mapping'],'shared':True,'selected_sales':['甲']}).json()
    assert repeated['duplicate_import'] is True
    latest=commit(client,[[*ROW[:6],'200.20',ROW[7]]])
    data=analyze(client)
    assert data['rows']==1 and data['totals']['sales']==200.2
    assert data['excluded']['older_versions']==1
    assert analyze(client,batch_id=first['id'])['totals']['sales']==100.1
    commit(client,start='2026-11-05',end='2026-11-11')
    assert analyze(client)['excluded']['overlapping_period']==2
    assert analyze(client,batch_id=latest['id'])['rows']==1


def test_shared_visibility_owner_permissions_and_auth(accounts):
    admin,app,_,_=accounts;link(admin);other,_=member(accounts)
    p=commit(admin)
    assert analyze(other)['rows']==0
    assert analyze(other,scope='shared')['rows']==1
    facts=other.get(BASE+'/facts?scope=shared').json()['items'];f=facts[0]
    assert not f['can_edit']
    assert other.put(BASE+'/facts/'+f['id']+'/resolve',json={'revision':1}).status_code==404
    assert other.put(BASE+'/imports/'+p['id']+'/visibility',json={'shared':False}).status_code==404
    assert admin.put(BASE+'/imports/'+p['id']+'/visibility',json={'shared':False}).status_code==200
    assert analyze(other)['rows']==0
    assert other.get(BASE+'/imports/'+p['id']+'/file').status_code==404
    assert TestClient(app).get(BASE+'/options').status_code==401
    assert admin.post(BASE+'/analyze',json={},headers={'Origin':'https://untrusted.invalid'}).status_code==403
    assert admin.get(BASE+'/options').headers['cache-control']=='no-store'


def test_private_reports_privileged_read_and_opt_in_sharing(accounts):
    admin,_,_,_=accounts;link(admin)
    alice,alice_user=member(accounts,'alice');bob,_=member(accounts,'bob')
    manager,_=member(accounts,'yangjialong')
    p,settings=preview(alice)
    settings.pop('shared')
    batch=alice.post(BASE+'/imports/'+p['id']+'/confirm',json=settings).json()
    assert batch['shared'] is False
    identifier=batch['id'];file_path=BASE+'/imports/'+identifier+'/file'
    assert analyze(alice)['totals']['sales']==100.1
    for client in (bob,):
        assert analyze(client)['rows']==0
        assert client.get(BASE+'/imports').json()==[]
        assert client.get(BASE+'/facts').json()['total']==0
        assert client.get(BASE+'/options').json()['owners']==[]
        assert not any(client.post(BASE+'/dimension-options',json={}).json()['fields'].values())
        assert client.get(file_path).status_code==404
        assert client.post(BASE+'/analyze',json={'owner_id':alice_user['id'],'batch_id':identifier}).json()['rows']==0
        for path in ('/analyze','/dimension-options'):
            assert client.post(BASE+path,json={'scope':'all'}).status_code==403
        for path in ('/imports','/options','/facts'):
            assert client.get(BASE+path+'?scope=all').status_code==403
    for client in (admin,manager):
        assert client.get(BASE+'/options').json()['can_view_all']
        assert analyze(client)['totals']['sales']==100.1
        assert client.get(file_path).status_code==200
        assert analyze(client,scope='mine')['rows']==0
        assert client.put(BASE+'/imports/'+identifier+'/visibility',json={'shared':True}).status_code==404
        assert client.post(BASE+'/imports/'+identifier+'/rematch',json={}).status_code==404
    alice.put(BASE+'/imports/'+identifier+'/visibility',json={'shared':True})
    assert analyze(bob)['rows']==0
    assert analyze(bob,scope='shared')['totals']['sales']==100.1
    assert bob.get(file_path).status_code==200
    assert len(bob.get(BASE+'/imports?scope=shared').json())==1
    alice.put(BASE+'/imports/'+identifier+'/visibility',json={'shared':False})
    assert analyze(bob,scope='shared')['rows']==0 and bob.get(file_path).status_code==404
    commit(alice,start='2026-10-01',end='2026-10-07',shared=False)
    assert analyze(alice)['rows']==2 and analyze(alice)['totals']['sales']==200.2


def test_alias_conflicts_sku_case_and_product_ambiguity(accounts):
    client,_,engine,_=accounts;row=link(client)
    for size in ('3x6','3x9'):
        r=client.post('/api/material-registry/records/products',json={'data':{'spu':'SPC000001','size':size,'product_type':'车棚'}})
        assert r.status_code==201
    assert client.post('/api/material-registry/records/aliases',json={'data':{'alias':'mpl','sales':'乙','department':'销售143部'}}).status_code==201
    with Session(engine) as s:
        index=registry(s);meta={'account':'AM01','marketplace':'US'}
        exact=match_fact({'asin':'B000000001','seller_sku':'Online-M'},meta,index)
        assert exact['dimensions']['sales']=='甲' and exact['ambiguous']['size']==['3x6','3x9']
        assert 'size' not in exact['dimensions']
        conflict=match_fact({'asin':'B000000001','seller_sku':'Online-M','campaign':'test-mpl-SP'},meta,index)
        assert conflict['status']=='ambiguous' and conflict['dimensions']['sales']=='甲'
        assert not any('销售别名' in e for e in conflict['evidence'])
        boundary=match_fact({'asin':'B000000001','seller_sku':'Online-M','campaign':'test-xxmpl-SP'},meta,index)
        assert boundary['status']=='ambiguous' and boundary['dimensions']['sales']=='甲'
        weak=match_fact({'asin':'B000000001','seller_sku':'online-m'},meta,index)
        assert 'ASIN 独立命中对应关系' in weak['evidence'] and weak['status']=='ambiguous'
        assert match_fact({'asin':'B000000001','seller_sku':'Online-M'},{'account':'OTHER','marketplace':'US'},index)['status']=='unmatched'
    commit(client)
    facts=client.get(BASE+'/facts?status=review').json()['items'];f=facts[0]
    assert len(facts)==1
    r=client.put(BASE+'/facts/'+f['id']+'/resolve',json={'revision':1,'link_id':row['id'],'product_id':f['attribution']['candidate_products'][0]['id']})
    assert r.status_code==200,r.text
    assert r.json()['attribution']['status']=='matched'
    assert client.put(BASE+'/facts/'+f['id']+'/resolve',json={'revision':1}).status_code==409
    assert analyze(client,group_by='size')['totals']['sales']==100.1
    assert client.get(BASE+'/facts').json()['items'][0]['audit']


def test_registry_wins_report_alias_and_manual_choice_is_preserved(accounts):
    client,_,_,_=accounts;r=link(client)
    client.post('/api/material-registry/records/aliases',json={'data':{'alias':'mpl','sales':'乙','department':'销售143部'}})
    commit(client,ads=True)
    f=client.get(BASE+'/facts').json()['items'][0]
    assert f['attribution']['dimensions']['sales']=='甲'
    response=client.put(BASE+'/facts/'+f['id']+'/resolve',json={'revision':f['revision'],'link_id':r['id']})
    assert response.status_code==200 and response.json()['attribution']['status']=='matched'
    assert response.json()['attribution']['dimensions']['sales']=='甲'
    assert client.post(BASE+'/imports/'+f['import_id']+'/rematch',json={}).json()['preserved_manual']==1
    assert client.get(BASE+'/facts').json()['items'][0]['attribution']['dimensions']['sales']=='甲'


def test_or_matching_single_identifier_and_registry_ownership(accounts):
    client,_,engine,_=accounts
    first=link(client);second=link(client,asin='B000000002',seller_sku='Other-SKU',sales='丙',link_name='另一链接')
    client.post('/api/material-registry/records/aliases',json={'data':{'alias':'mpl','sales':'乙','department':'销售143部','team':'乙团队','group':'乙组'}})
    with Session(engine) as session:
        index=registry(session);meta={'account':'AM01','marketplace':'US'}
        for data in ({'asin':'UNKNOWN','seller_sku':'Online-M'},{'asin':'B000000001','seller_sku':'UNKNOWN'},{'asin':'B000000001'},{'seller_sku':'Online-M'}):
            attr=match_fact(data,meta,index)
            assert attr['status']=='matched' and attr['dimensions']['sales']=='甲'
        attr=match_fact({'asin':'B000000002','seller_sku':'Online-M'},meta,index)
        assert {r['id'] for r in attr['candidate_links']}=={first['id'],second['id']}
        assert attr['dimensions']['sales']=='甲'
        attr=match_fact({'asin':'B000000001','seller_sku':'NEW#mpl-1103'},meta,index)
        assert attr['dimensions']['sales']=='甲' and 'team' not in attr['dimensions'] and 'group' not in attr['dimensions']
        assert not any('销售别名' in e for e in attr['evidence'])
        assert match_fact({'asin':'B000000001','seller_sku':'MPL-PRODUCT-CODE'},meta,index)['dimensions']['sales']=='甲'
    p,settings=preview(client)
    settings['mapping']['seller_sku']=-1
    assert client.post(BASE+'/imports/'+p['id']+'/check',json=settings).json()['rows']==1
    settings['mapping']['asin']=-1
    assert client.post(BASE+'/imports/'+p['id']+'/check',json=settings).status_code==422


def test_report_aliases_never_assign_or_override_registry_sales(accounts):
    client,_,engine,_=accounts;link(client)
    for alias,name in [('mpl','乙'),('fhx','丙')]:
        client.post('/api/material-registry/records/aliases',json={'data':{'alias':alias,'sales':name,'department':'销售143部'}})
    with Session(engine) as session:
        attr=match_fact({'asin':'B000000001','seller_sku':'NEW#mpl-1103','campaign':'SP-fhx-X'},{'account':'AM01','marketplace':'US'},registry(session))
        assert attr['status']=='matched' and attr['dimensions']['sales']=='甲'
        unknown=match_fact({'asin':'UNKNOWN','seller_sku':'NEW#mpl-1103','campaign':'SP-fhx-X'},{'account':'AM01','marketplace':'US'},registry(session))
        assert unknown['status']=='unmatched' and 'sales' not in unknown['dimensions']
    link(client,seller_sku='SECOND',sales='乙')
    with Session(engine) as session:
        shared_asin=match_fact({'asin':'B000000001','campaign':'SP-mpl-X'},{'account':'AM01','marketplace':'US'},registry(session))
        assert 'sales' not in shared_asin['dimensions'] and shared_asin['ambiguous']['sales']==['乙','甲']


def test_dimension_options_spu_to_sizes_and_parent_to_children(accounts):
    client,_,_,_=accounts
    link(client)
    link(client,asin='B000000002',seller_sku='Other-SKU',spu='SPC000002',sales='乙',team='乙团队')
    for spu,kind,series,size in [('SPC000001','车棚','铁皮','3x6'),('SPC000001','车棚','铁皮','3x9'),('SPC000002','凉亭','铝合金','4x4')]:
        client.post('/api/material-registry/records/products',json={'data':{'spu':spu,'product_type':kind,'series':series,'size':size}})
    commit(client,[ROW,['P2','B000000002','Other-SKU',5,8,1,'50',1]])
    def fields(filters):
        r=client.post(BASE+'/dimension-options',json={'filters':filters});assert r.status_code==200,r.text
        return r.json()['fields']
    assert fields({'spu':'SPC000001'})['size']==['3x6','3x9']
    assert fields({'spu':'SPC000002'})['size']==['4x4']
    assert fields({'product_type':'车棚'})['series']==['铁皮']
    assert fields({'product_type':'凉亭'})['spu']==['SPC000002']
    assert fields({'team':'乙团队'})['sales']==['乙']
    assert fields({'spu':'SPC000001','size':'3x6'})['size']==['3x6','3x9']
    assert fields({'spu':'SPC000001','size':'3x6'})['spu']==['SPC000001','SPC000002']
    assert client.post(BASE+'/dimension-options',json={'filters':{'nonexistent':'X'}}).status_code==422


def test_daily_ads_revisions_and_currency_validation(accounts):
    client,_,_,_=accounts;link(client)
    rows=[ADROW,['2026-11-05',*ADROW[1:]]]
    batch=commit(client,rows,True)
    data=analyze(client,kind='ads',metric='spend')
    assert data['rows']==2 and data['totals']['spend']==10.2 and data['totals']['ad_sales']==80.4
    assert [p['period'] for p in data['trend']]==['2026-11-03','2026-11-05']
    assert 'sales' not in data['totals']
    commit(client,[['2026-11-05',*ADROW[1:8],'10.20',*ADROW[9:]]],True)
    current=analyze(client,kind='ads',metric='spend')
    assert current['totals']['spend']==15.3 and current['excluded']['duplicate_facts']==1
    p,s=preview(client,ads=True)
    assert client.post(BASE+'/imports/'+p['id']+'/check',json={**s,'currency':'EUR'}).json()['invalid']==1


def test_bad_rows_block_commit_duplicate_rows_dont_double_count(accounts):
    client,_,_,_=accounts;link(client)
    result=commit(client,[ROW,ROW]);assert result['report']['rows']==1 and result['report']['duplicates']==1
    p,s=preview(client,[ROW,[*ROW[:6],'200',ROW[7]]])
    assert client.post(BASE+'/imports/'+p['id']+'/check',json=s).json()['invalid']==1
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json=s).status_code==422
    assert analyze(client)['rows']==1
