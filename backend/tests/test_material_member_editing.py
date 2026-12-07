from fastapi.testclient import TestClient

from test_auth import accounts, member
from test_sales_analysis import link, commit, BASE as SALES
from test_material_registry import records, upload
from test_material_corrections import check, save

BASE='/api/material-registry'


def payload(rows,**data):
    return {'kind':'links','records':[{'id':r['id'],'revision':r['revision']} for r in rows],'data':data}


def test_member_bulk_edits_all_fields_audits_and_syncs_private_reports(accounts):
    admin,app,_,_=accounts
    a=link(admin);b=link(admin,seller_sku='Other')
    uploader,_=member(accounts,'uploader');editor,_=member(accounts,'editor')
    commit(uploader,shared=False);commit(uploader,ads=True,shared=False)
    response=editor.post(BASE+'/bulk-edit',json=payload([a,b],link_name='更正链接',spu='NEW-SPU',sales='新销售',team=''))
    assert response.status_code==200,response.text
    assert response.json()=={'updated':2,'skipped':0}
    saved=records(editor,'links')['items']
    for row in saved:
        assert row['data']['link_name']=='更正链接' and row['data']['spu']=='NEW-SPU'
        assert row['data']['team']=='' and row['revision']==2
        assert row['data']['seller_sku'] in ('Online-M','Other')
        assert editor.get(BASE+'/records/'+row['id']+'/history').json()[0]['actor']=='editor'
    facts=uploader.get(SALES+'/facts').json()['items']
    assert len(facts)==2
    assert all(f['attribution']['dimensions']['sales']=='新销售' for f in facts)
    assert all(f['attribution']['dimensions']['link_name']=='更正链接' for f in facts)
    assert editor.get(SALES+'/facts').json()['total']==0
    assert TestClient(app).post(BASE+'/bulk-edit',json=payload(saved,sales='unauth')).status_code==401
    assert editor.post(BASE+'/bulk-edit',json=payload(saved,sales='新销售')).json()=={'updated':0,'skipped':2}


def test_bulk_conflicts_versions_and_validation_are_atomic(accounts):
    admin,_,_,_=accounts
    a=link(admin);b=link(admin,sales='另一个销售')
    editor,_=member(accounts)
    assert editor.post(BASE+'/bulk-edit',json=payload([a,b],sales='同一销售')).status_code==409
    assert all(r['revision']==1 for r in records(admin,'links')['items'])
    assert editor.put(BASE+'/records/'+a['id'],json={'data':a['data']|{'link_name':'已修改'},'revision':1}).status_code==200
    assert editor.post(BASE+'/bulk-edit',json=payload([a,b],sales='覆盖')).status_code==409
    assert next(r for r in records(admin,'links')['items'] if r['id']==b['id'])['data']['sales']=='另一个销售'
    assert editor.post(BASE+'/bulk-edit',json=payload([b],asin='')).status_code==422
    assert editor.post(BASE+'/bulk-edit',json=payload([b],not_a_field='x')).status_code==422
    assert editor.post(BASE+'/bulk-edit',json=payload([b,b],sales='x')).status_code==422
    assert editor.post(BASE+'/bulk-edit',json=payload([b])|{'kind':'products','data':{'size':'3x6'}}).status_code==409


def test_member_spreadsheet_overwrites_link_identifiers_and_dimensions(accounts):
    admin,_,_,_=accounts;a=link(admin,link_name='错误链接')
    editor,_=member(accounts)
    p=upload(editor,['记录ID','记录版本','匹配链接','ASIN','online_sku','spu料号'],
             [[a['id'],1,'正确链接','B000000009','CORRECT-SKU','CORRECT-SPU']])
    c=check(editor,p)
    assert c['counts']=={'ready':1}
    assert save(editor,p,c).status_code==200
    row=records(admin,'links')['items'][0]
    assert row['data']['link_name']=='正确链接'
    assert row['data']['asin']=='B000000009'
    assert row['data']['seller_sku']=='CORRECT-SKU'
    assert row['data']['spu']=='CORRECT-SPU'
    assert row['data']['sales']==a['data']['sales']
