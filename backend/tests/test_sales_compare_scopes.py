from fastapi.testclient import TestClient

from test_auth import accounts, member
from test_sales_analysis import BASE, ROW, ADROW, link, commit, analyze


def post(client,path,body):
    response=client.post(BASE+path,json=body)
    assert response.status_code==200,response.text
    return response.json()


def seed(client):
    for number,sales,spu,size in [(1,'甲','SPC001','3x3'),(2,'甲','SPC002','3x6'),(3,'乙','SPC003','3x6'),(4,'乙','SPC004','3x9')]:
        link(client,asin=f'B{number:09}',seller_sku=f'Online-{number}',sales=sales,spu=spu,link_name=f'链接{number}')
        client.post('/api/material-registry/records/products',json={'data':{'spu':spu,'size':size,'product_type':'车棚'}}).raise_for_status()
    rows=[['P',f'B{n:09}',f'Online-{n}',n*10,20,n,str(n*100),n] for n in range(1,5)]
    commit(client,rows)
    return rows


def test_multiselect_or_within_and_across_and_hierarchical_options(accounts):
    client,_,_,_=accounts;seed(client)
    result=analyze(client,filters={'sales':['甲','乙'],'spu':['SPC001','SPC003']})
    assert result['rows']==2 and result['totals']['sales']==400
    result=analyze(client,filters={'sales':['甲'],'spu':['SPC001','SPC003']})
    assert result['rows']==1 and result['totals']['sales']==100
    result=post(client,'/dimension-options',{'filters':{'spu':['SPC001','SPC003']}})
    assert result['fields']['size']==['3x3','3x6']
    assert analyze(client,filters={'spu':[]})['rows']==4
    assert analyze(client,filters={'spu':['MISSING']})['rows']==0


def test_independent_many_to_many_links_and_weighted_metrics(accounts):
    client,_,_,_=accounts;seed(client)
    settings={'base_sales':'甲','peer_sales':'乙'}
    options=post(client,'/period-comparison/links',settings)
    assert len(options['base'])==len(options['peer'])==2
    own={o['name']:o['id'] for o in options['base']}
    peer={o['name']:o['id'] for o in options['peer']}
    result=post(client,'/period-comparison',{**settings,'base_links':[own['链接1']],
                'peer_links':[peer['链接3'],peer['链接4']]})
    assert result['base']['data']['totals']['sales']==100
    assert result['peer']['data']['totals']['sales']==700
    assert result['peer']['data']['totals']['unit_session_rate']==.1
    assert result['periods'][0]['comparable'] and not result['overlap']
    assert len(result['peer']['data']['links'])==2
    independent=post(client,'/period-comparison',{**settings,'base_filters':{'spu':['SPC001']},'peer_filters':{'size':['3x9']}})
    assert independent['base']['data']['totals']['sales']==100
    assert independent['peer']['data']['totals']['sales']==400
    fields=post(client,'/period-comparison/links',{**settings,'base_filters':{'spu':['SPC001']}})
    assert fields['base_fields']['size']==['3x3']
    assert fields['peer_fields']['size']==['3x6','3x9']
    # Default own reports can include the peer, but selecting a disjoint own link removes overlap.
    disjoint=post(client,'/period-comparison',{'peer_sales':'乙','base_links':[own['链接1']]})
    assert not disjoint['overlap'] and disjoint['periods'][0]['comparable']
    assert post(client,'/period-comparison',{'peer_sales':'乙'})['overlap']


def test_link_groups_include_all_asins_but_keep_stores_separate(accounts):
    client,_,_,_=accounts
    link(client,link_name='同名链接')
    link(client,asin='B000000002',seller_sku='Online-N',link_name='同名链接')
    link(client,account='AM02',link_name='同名链接')
    commit(client,[ROW,['P','B000000002','Online-N',20,40,4,'200',4]])
    commit(client,account='AM02')
    options=post(client,'/period-comparison/links',{'base_sales':'甲'})['base']
    assert len(options)==2 and {o['account'] for o in options}=={'AM01','AM02'}
    target=next(o['id'] for o in options if o['account']=='AM01')
    result=post(client,'/period-comparison',{'base_sales':'甲','base_links':[target]})
    assert result['base']['data']['rows']==2 and result['base']['data']['totals']['sales']==300.1


def test_private_link_options_and_saved_presets_do_not_grant_access(accounts):
    admin,app,_,_=accounts
    rows=seed(admin)
    alice,_=member(accounts,'alice');bob,_=member(accounts,'bob')
    options=post(admin,'/period-comparison/links',{'base_sales':'甲','peer_sales':'乙'})
    peer_key=options['peer'][0]['id']
    # Saving IDs is configuration only, never a way to read another account's private data.
    admin_batches=admin.get(BASE+'/imports').json()
    for batch in admin_batches:
        if batch['status']=='committed':admin.put(BASE+'/imports/'+batch['id']+'/visibility',json={'shared':False}).raise_for_status()
    assert post(alice,'/period-comparison/links',{'peer_sales':'乙'})['peer']==[]
    settings={'peer_sales':'乙','peer_links':[peer_key],'base_filters':{'spu':['SPC001','SPC002']}}
    saved=post(alice,'/comparison-presets',{'name':'我的车棚对比','settings':settings})
    assert alice.get(BASE+'/comparison-presets').json()[0]['settings']['peer_links']==[peer_key]
    assert bob.get(BASE+'/comparison-presets').json()==[]
    assert admin.get(BASE+'/comparison-presets').json()==[]
    assert bob.delete(BASE+'/comparison-presets/'+saved['id']).status_code==404
    assert post(alice,'/period-comparison',saved['settings'])['peer']['data']['rows']==0
    assert alice.delete(BASE+'/comparison-presets/'+saved['id']).status_code==200
    assert alice.get(BASE+'/comparison-presets').json()==[]
    assert TestClient(app).get(BASE+'/comparison-presets').status_code==401
    assert alice.post(BASE+'/comparison-presets',json={'name':' ','settings':{}}).status_code==422
    assert alice.post(BASE+'/period-comparison',json={'peer_filters':{'sales':['甲']}}).status_code==422


def test_selected_links_attach_ads_once_and_exclude_unselected_links(accounts):
    client,_,_,_=accounts
    seed(client)
    ads=[]
    for n in range(1,5):
        ads.append([ADROW[0],f'Online-{n}',f'B{n:09}',*ADROW[3:8],str(n*10),str(n*100),n,n])
    commit(client,ads,ads=True)
    options=post(client,'/period-comparison/links',{'base_sales':'甲','peer_sales':'乙'})
    own=next(o['id'] for o in options['base'] if o['name']=='链接2')
    result=post(client,'/period-comparison',{'base_sales':'甲','peer_sales':'乙','base_links':[own]})
    assert result['base']['data']['totals']['spend']==20
    assert result['base']['data']['totals']['promotion_ratio']==.1
    assert result['peer']['data']['totals']['spend']==70
