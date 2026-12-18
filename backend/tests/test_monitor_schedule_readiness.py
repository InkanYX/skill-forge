import json

from sqlalchemy.orm import Session
from test_auth import accounts
from test_competitor_monitor import BODY, BASE, create, queue
from app.competitor_monitor_models import MonitorRun


def partial_run(client,engine,target,*,identity=True,rating=False):
    run=queue(client,target)
    with Session(engine) as session,session.begin():
        row=session.get(MonitorRun,run['id'])
        row.status='partial';row.active_key=None
        row.observation=json.dumps({'identity_verified':identity,'gallery_complete':True})
        row.result=json.dumps({'coverage':'partial','price':{'status':'unverified','reason':'卖家未验证'},
            'images':{'status':'baseline'},'rating':{'status':'baseline' if rating else 'disabled'},
            'variations':{'status':'suspected_split','coverage':'complete'}})


def test_partial_results_enable_schedule_without_promoting_price(accounts):
    client,_,engine,_=accounts
    target=create(client)
    partial_run(client,engine,target)
    path=BASE+'/targets/'+target['id']
    detail=client.get(path).json()
    assert detail['can_schedule']
    assert detail['latest']['status']=='partial'
    assert detail['latest']['result']['price']['status']=='unverified'
    assert detail['schedule_readiness']['verified']==['商品图片']
    assert '卖家未验证' in detail['schedule_readiness']['warnings'][0]
    enabled=client.put(path,json={**BODY,'revision':target['revision'],'enabled':True})
    assert enabled.status_code==200,enabled.text
    assert enabled.json()['enabled'] and enabled.json()['next_due']


def test_invalid_identity_and_changed_config_still_block(accounts):
    client,_,engine,_=accounts
    target=create(client)
    partial_run(client,engine,target,identity=False)
    path=BASE+'/targets/'+target['id']
    detail=client.get(path).json()
    assert not detail['can_schedule']
    assert '规格未验证' in detail['schedule_readiness']['reason']
    partial_run(client,engine,target)
    response=client.put(path,json={**BODY,'variant':'new-size','enabled':True,'revision':target['revision']})
    assert response.status_code==409
    assert '已变更' in response.json()['detail']


def test_rating_or_variations_work_independently_of_gallery(accounts):
    client,_,engine,_=accounts
    target=create(client,monitor_rating=True,monitor_variations=True,
        expected_children=['B012345678','B012345679'])
    partial_run(client,engine,target,rating=True)
    with Session(engine) as session,session.begin():
        row=session.query(MonitorRun).filter_by(target_id=target['id']).one()
        row.observation=json.dumps({'identity_verified':True,'gallery_complete':False})
        result=json.loads(row.result);result['images']={'status':'unverified'}
        row.result=json.dumps(result)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['can_schedule']
    assert detail['schedule_readiness']['verified']==['评分','变体']


def test_unverified_channels_do_not_unlock_and_walmart_ignores_zip(accounts):
    client,_,engine,_=accounts
    target=create(client,url='https://www.walmart.com/ip/123')
    partial_run(client,engine,target)
    path=BASE+'/targets/'+target['id']
    body={**BODY,'url':target['url'],'postal_code':'90210','enabled':True,'revision':target['revision']}
    assert client.put(path,json=body).status_code==200
    with Session(engine) as session,session.begin():
        row=session.query(MonitorRun).filter_by(target_id=target['id']).one()
        row.result=json.dumps({'price':{'status':'unverified'},'images':{'status':'unverified'}})
    assert not client.get(path).json()['can_schedule']
