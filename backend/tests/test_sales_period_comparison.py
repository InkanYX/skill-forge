from fastapi.testclient import TestClient
from test_auth import accounts, member
from test_sales_analysis import BASE, ROW, ADROW, link, commit

PEER_ROW=['P2','B000000002','Online-N',20,60,3,'200',3]
PEER_AD=['2026-11-03','Online-N','B000000002',*ADROW[3:8],'10','100',2,2]


def compare(client, **patch):
    response=client.post(BASE+'/period-comparison',json=patch)
    assert response.status_code==200,response.text
    return response.json()


def relations(client):
    link(client)
    link(client,asin='B000000002',seller_sku='Online-N',sales='乙',spu='SPC000002')


def test_default_is_current_uploads_and_peer_requires_visibility(accounts):
    admin,app,_,_=accounts
    relations(admin)
    alice,_=member(accounts,'alice')
    commit(alice,shared=False)
    private=commit(admin,[PEER_ROW],shared=False)
    result=compare(alice)
    assert result['peer'] is None and result['base']['data']['totals']['sales']==100.1
    assert result['base']['name']=='我的数据（本人上传）'
    options=alice.post(BASE+'/period-comparison/options',json={}).json()
    assert options=={'sales':['甲'],'own_sales':['甲']}
    hidden=compare(alice,peer_sales='乙')
    assert hidden['peer']['data']['rows']==0
    assert hidden['periods'][0]['peer'] is None and not hidden['periods'][0]['comparable']
    assert alice.post(BASE+'/analyze',json={'scope':'all'}).status_code==403
    assert alice.post(BASE+'/analyze',json={'scope':'visible'}).json()['rows']==1
    admin.put(BASE+'/imports/'+private['id']+'/visibility',json={'shared':True})
    assert alice.post(BASE+'/period-comparison/options',json={}).json()['sales']==['乙','甲']
    shared=compare(alice,peer_sales='乙')
    assert shared['peer']['data']['totals']['sales']==200
    assert shared['periods'][0]['comparable'] and not shared['overlap']
    assert TestClient(app).post(BASE+'/period-comparison',json={}).status_code==401


def test_exact_period_alignment_and_ad_metrics_are_independent(accounts):
    client,_,_,_=accounts
    relations(client)
    commit(client,[ROW,PEER_ROW])
    commit(client,[ADROW,PEER_AD],ads=True)
    result=compare(client,base_sales='甲',peer_sales='乙')
    period=result['periods'][0]
    assert period['comparable']
    assert period['base']['metrics']['sales']==100.1 and period['peer']['metrics']['sales']==200
    assert period['base']['metrics']['spend']==5.1 and period['peer']['metrics']['spend']==10
    assert period['base']['metrics']['unit_session_rate']==0.2
    assert period['peer']['metrics']['unit_session_rate']==0.15
    assert period['base']['ad_days']==period['peer']['ad_days']==1
    assert period['base']['metrics']['promotion_ratio']==5.1/100.1
    assert compare(client)['base']['data']['totals']['sales']==300.1
    assert compare(client,peer_sales='乙')['overlap']
    response=client.post(BASE+'/period-comparison',json={'base_sales':'甲','peer_sales':'甲'})
    assert response.status_code==422


def test_different_periods_never_compare_and_product_filters_apply_to_both(accounts):
    client,_,_,_=accounts
    relations(client)
    commit(client)
    commit(client,[PEER_ROW],start='2026-11-08',end='2026-11-14')
    result=compare(client,base_sales='甲',peer_sales='乙')
    assert len(result['periods'])==2 and not any(p['comparable'] for p in result['periods'])
    assert result['periods'][0]['base'] is None and result['periods'][1]['peer'] is None
    filtered=compare(client,base_sales='甲',peer_sales='乙',filters={'spu':'SPC000001'})
    assert filtered['base']['data']['rows']==1 and filtered['peer']['data']['rows']==0
    assert client.post(BASE+'/period-comparison',json={'filters':{'sales':'甲'}}).status_code==422
    assert client.post(BASE+'/period-comparison',json={'start':'2026-12-03','end':'2026-11-01'}).status_code==422
    options=client.post(BASE+'/period-comparison/options',json={'start':'2026-11-01','end':'2026-11-07'}).json()
    assert options['sales']==['甲']


def test_privileged_user_can_compare_private_reports_without_changing_ownership(accounts):
    admin,_,_,_=accounts
    relations(admin)
    alice,_=member(accounts,'alice')
    bob,_=member(accounts,'bob')
    manager,_=member(accounts,'yangjialong')
    commit(alice,shared=False)
    commit(bob,[PEER_ROW],shared=False)
    assert compare(admin)['base']['data']['rows']==0
    for viewer in (admin,manager):
        result=compare(viewer,base_sales='甲',peer_sales='乙')
        assert result['periods'][0]['comparable']
        assert not any(batch['can_edit'] for batch in result['peer']['data']['imports'])
    assert compare(alice,peer_sales='乙')['peer']['data']['rows']==0
