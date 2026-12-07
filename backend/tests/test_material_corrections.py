from app.material_registry import read_xlsx
from test_auth import accounts,member
from test_material_registry import upload,records
from test_sales_analysis import link

BASE='/api/material-registry'


def settings(p):return {'sheets':[{'name':s['name'],'kind':s['kind'] or 'links','mapping':s['mapping'] if s['kind'] else s['mappings']['links']} for s in p['sheets']]}


def check(client,p):
    r=client.post(BASE+'/imports/'+p['id']+'/corrections/check',json=settings(p))
    assert r.status_code==200,r.text
    return r.json()


def save(client,p,checked,keys=None):
    return client.post(BASE+'/imports/'+p['id']+'/corrections/confirm',json={**settings(p),'token':checked['token'],'selected_rows':keys or [e['key'] for e in checked['items'] if e['status']=='ready']})


def test_correction_preserves_blanks_audits_selection_and_export(accounts):
    client,_,_,_=accounts;a=link(client,team='旧团队');b=link(client,sku='SPC000001_P2')
    exported=client.get(BASE+'/corrections/export',params={'kind':'links','spu':'spc000001'})
    assert exported.status_code==200
    source=read_xlsx(exported.content)[0]
    assert source['headers'][:2]==['记录ID','记录版本'] and len(source['rows'])==2
    p=upload(client,['记录ID','记录版本','online_sku','销售','团队'],[[a['id'],1,'','乙','[清空]'],[b['id'],1,'','丙','']])
    c=check(client,p);assert c['counts']=={'ready':2}
    assert records(client,'links')['items'][0]['data']['sales']=='甲'
    r=save(client,p,c,[c['items'][0]['key']]);assert r.status_code==200,r.text
    assert r.json()['updated']==1 and r.json()['skipped']==1
    rows={r['id']:r for r in records(client,'links')['items']}
    assert rows[a['id']]['data']['sales']=='乙' and rows[a['id']]['data']['seller_sku']=='Online-M'
    assert rows[a['id']]['data']['team']=='' and rows[b['id']]['data']['sales']=='甲'
    history=client.get(BASE+'/records/'+a['id']+'/history').json()
    assert history[0]['action']=='correct' and history[0]['before']['data']['sales']=='甲'
    assert rows[a['id']]['source']['corrections'][0]['import_id']==p['id']
    assert save(client,p,c,[c['items'][0]['key']]).json()==r.json()
    assert save(client,p,c,[c['items'][1]['key']]).status_code==409
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json=settings(p)).status_code==409


def test_natural_match_or_identifiers_and_ambiguous_records(accounts):
    client,_,_,_=accounts;link(client)
    p=upload(client,['账号','站点','online_sku','销售'],[['AM01','US','Online-M','乙']])
    c=check(client,p);assert c['counts']=={'ready':1}
    assert save(client,p,c).status_code==200
    p=upload(client,['账号','站点','ASIN','销售'],[['AM01','US','B000000001','丙']])
    assert check(client,p)['counts']=={'ready':1}
    link(client,seller_sku='Other',sales='丁')
    p=upload(client,['账号','站点','ASIN','销售'],[['AM01','US','B000000001','丙']])
    assert check(client,p)['counts']=={'invalid':1}
    p=upload(client,['spu料号','销售','online_sku'],[['SPC000001','丙','']])
    assert check(client,p)['counts']=={'invalid':1}
    p=upload(client,['账号','站点','online_sku','销售'],[['NOACCOUNT','US','Online-M','丙']])
    assert check(client,p)['counts']=={'invalid':1}


def test_spu_exact_search_manual_edit_and_correction_revision(accounts):
    client,_,_,_=accounts;a=link(client);link(client,spu='SPC0000010',seller_sku='Other')
    assert records(client,'links',spu=' spc000001 ')['total']==1
    p=upload(client,['记录ID','记录版本','online_sku','spu料号'],[[a['id'],1,'','SPC-NEW']]);c=check(client,p)
    assert client.put(BASE+'/records/'+a['id'],json={'data':a['data']|{'sales':'新销售'},'revision':1}).status_code==200
    assert save(client,p,c).status_code==409
    assert check(client,p)['counts']=={'invalid':1}
    assert records(client,'links',spu='SPC-NEW')['total']==0
    p=upload(client,['记录ID','记录版本','online_sku','spu料号'],[[a['id'],2,'','SPC-NEW']]);c=check(client,p)
    assert save(client,p,c).status_code==200
    assert records(client,'links',spu='SPC-NEW')['total']==1


def test_permissions_duplicates_and_atomic_conflict(accounts):
    admin,_,_,_=accounts;a=link(admin);b=link(admin,sales='乙')
    p=upload(admin,['记录ID','online_sku','销售'],[[a['id'],'','统一'],[b['id'],'','统一']]);c=check(admin,p)
    assert save(admin,p,c).status_code==409
    assert {r['data']['sales'] for r in records(admin,'links')['items']}=={'甲','乙'}
    p=upload(admin,['记录ID','online_sku','销售'],[[a['id'],'','丙'],[a['id'],'','丁']])
    assert check(admin,p)['counts']=={'invalid':2}
    other,_=member(accounts)
    assert other.get(BASE+'/corrections/export').status_code==200
    assert other.post(BASE+'/imports/'+p['id']+'/corrections/check',json=settings(p)).status_code==200
    assert other.post(BASE+'/imports/'+p['id']+'/corrections/confirm',json={**settings(p),'token':'0'*64,'selected_rows':['数据:2']}).status_code==409
    p=upload(other,['记录ID','记录版本','业务链接名','online_sku','销售'],[[a['id'],1,'新链接','','丙']])
    c=check(other,p)
    assert save(other,p,c).status_code==200
    row=next(r for r in records(other,'links')['items'] if r['id']==a['id'])
    assert row['data']['sales']=='丙' and row['data']['seller_sku']=='Online-M'


def test_product_correction_without_id_and_clear_required_rejected(accounts):
    client,_,_,_=accounts
    client.post(BASE+'/records/products',json={'data':{'spu':'SPU1','size':'3x6','series':'旧系列'}})
    p=upload(client,['SPU料号','尺寸','产品系列'],[['SPU1','3x6','新系列']]);c=check(client,p)
    assert save(client,p,c).status_code==200
    row=records(client)['items'][0]
    p=upload(client,['记录ID','SPU料号','尺寸'],[[row['id'],'[清空]','3x6']])
    assert check(client,p)['counts']=={'invalid':1}
    assert records(client)['items'][0]['data']['spu']=='SPU1'
