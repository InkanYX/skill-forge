import copy
import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.keyword_trends import KeywordTrend, TrendClient, process_trend_one, recover_trends
from app.sellersprite import ResearchError
from test_auth import accounts, member
from test_keyword_rankings import submit as create_snapshot, ASIN


def response(kind='info'):
    row = {'date': '2026-11-25'}
    if kind == 'info':
        row['priceDistribution'] = dict(display='$29.99', origin='$39.99', strikethrough='', deal='', prime='', coupon=['10%'], promotion=[], subscribe=[], other=[])
    elif kind == 'bsr': row['values'] = [{'categoryId':'root', 'rank':123}]
    elif kind == 'ads': row['added'] = [{'campaignId':'c1', 'campaignName':'test', 'campaignType':'SP'}]
    else:
        row.update(previous={'title':'old', 'image':{'url':'https://example.com/old.png'}},
                   current={'title':'new', 'image':{'url':'https://example.com/new.png'}})
    return {'status':200, 'cost_credits':3, 'data':{'asin':ASIN, 'country':'US', 'searchTerm':'garden shelter',
        'dateRangeNotice':'测试覆盖范围', 'categoryTree':[{'categoryId':'root','name':'Garden','root':True}], 'trends':[row]}}


class Fake:
    calls = []
    failure = None
    result = None
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def call(self, name, args):
        self.calls.append((name,args))
        if self.failure: raise self.failure
        kind = 'bsr' if name.endswith('bsr_trends') else 'info' if name.endswith('info_trends') else 'ads' if name.endswith('ad_change_trends') else 'listing'
        return copy.deepcopy(self.result if self.result is not None else response(kind))


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr('app.keyword_rankings.shared_key', lambda:'fake')
    monkeypatch.setattr('app.keyword_trends.xiyou_key', lambda:'fake')
    Fake.calls, Fake.failure, Fake.result = [], None, None


def path(snapshot): return '/api/keyword-rankings/snapshots/'+snapshot['id']+'/trends'


def submit(client,snapshot,**changes):
    return client.post(path(snapshot),json={'request_id':str(uuid4()),'kind':'info',
        'start_date':'2026-11-20','end_date':'2026-11-30','accept_cost':True,**changes})


def test_durable_rank_positions_idempotency_and_reusable_asin_events(accounts):
    client,_,engine,_=accounts
    snapshot=create_snapshot(client).json()
    rid=str(uuid4())
    first=submit(client,snapshot,request_id=rid).json()
    assert first['status']=='queued' and not Fake.calls
    assert submit(client,snapshot,request_id=rid).json()['id']==first['id']
    assert submit(client,snapshot,refresh=True).json()['id']==first['id']
    assert process_trend_one(engine,Fake) and not process_trend_one(engine,Fake)
    saved=client.get(path(snapshot)).json()['items'][0]
    assert saved['result']['trends'][0]['priceDistribution']['display']=='$29.99'
    assert saved['cost_credits']==3 and saved['status']=='succeeded'
    assert submit(client,snapshot).json()['cache_hit']
    assert submit(client,snapshot,request_id=rid,kind='ads').status_code==409
    name,args=Fake.calls[0]
    assert name=='get_asin_info_trends' and args['asin']==ASIN and args['country']=='US'
    assert 'keyword' not in args and args['user_task'] and args['intent_summary']
    for kind in ('bsr','ads','listing'):
        event=submit(client,snapshot,kind=kind,keyword='other').json()
        assert event['keyword']==''
        process_trend_one(engine,Fake)
        assert submit(client,snapshot,kind=kind,keyword='second').json()['id']==event['id']
        assert 'keyword' not in Fake.calls[-1][1]
    assert len(Fake.calls)==4
    assert submit(client,snapshot,refresh=True).json()['id']!=first['id']


def test_automatic_team_trends_are_read_only(accounts):
    admin,_,engine,_=accounts
    alice,_=member(accounts,'alice');bob,_=member(accounts,'bob')
    snapshot=create_snapshot(alice).json()
    value=submit(alice,snapshot).json();process_trend_one(engine,Fake)
    for actor in (admin,bob):
        assert actor.get(path(snapshot)).json()['items'][0]['id']==value['id']
        assert submit(actor,snapshot).status_code==404
    alice.put('/api/keyword-rankings/snapshots/'+snapshot['id']+'/sharing',json={'shared':True})
    assert bob.get(path(snapshot)).json()['items'][0]['id']==value['id']
    assert submit(bob,snapshot).status_code==404
    assert alice.put('/api/keyword-rankings/snapshots/'+snapshot['id']+'/sharing',json={'shared':False}).status_code==409
    assert bob.get(path(snapshot)).status_code==200


def test_unknown_never_auto_retries_and_owner_must_check(accounts):
    client,_,engine,_=accounts;snapshot=create_snapshot(client).json()
    value=submit(client,snapshot).json();Fake.failure=ResearchError('超时',uncertain=True)
    process_trend_one(engine,Fake)
    assert not process_trend_one(engine,Fake)
    assert submit(client,snapshot,refresh=True).json()['id']==value['id']
    endpoint='/api/keyword-rankings/trends/'+value['id']+'/resolve'
    assert client.post(endpoint,json={'checked_provider':False}).status_code==422
    assert client.post(endpoint,json={'checked_provider':True}).json()['status']=='failed'
    retry=submit(client,snapshot,refresh=True).json()
    assert retry['id']!=value['id']
    with Session(engine) as session:
        session.get(KeywordTrend,retry['id']).status='running';session.commit()
    recover_trends(engine)
    assert submit(client,snapshot,refresh=True).json()['status']=='unknown'
    assert len(Fake.calls)==1


def test_empty_data_validation_and_business_error_preserve_cost(accounts):
    client,_,engine,_=accounts;snapshot=create_snapshot(client).json()
    for values in ({'accept_cost':False},{'kind':'rank'},{'start_date':'2026-12-01','end_date':'2026-11-01'},
                   {'end_date':'2099-01-01'},{'start_date':'2026-01-01'}):
        assert submit(client,snapshot,**values).status_code==422
    submit(client,snapshot);Fake.result=response();Fake.result['data']['trends']=[]
    process_trend_one(engine,Fake)
    assert client.get(path(snapshot)).json()['items'][0]['status']=='succeeded'
    submit(client,snapshot,refresh=True)
    Fake.result={'status':400,'cost_credits':0,'data':{'error':True,'reason':'NoAvailableDateIntersection'}}
    process_trend_one(engine,Fake)
    view=client.get(path(snapshot)).json()['items'][0]
    assert view['status']=='failed' and view['cost_credits']==0 and view['result'] is None
    submit(client,snapshot,refresh=True);Fake.result=response();Fake.result['data']['asin']='B099999999'
    process_trend_one(engine,Fake)
    view=client.get(path(snapshot)).json()['items'][0]
    assert view['status']=='unknown' and view['cost_credits']==3


def test_rpc_uses_team_xiyou_bearer_and_fixed_allowed_tools():
    calls=[]
    def handler(request):
        assert str(request.url)=='https://mcp.xydc.com/mcp'
        assert request.headers['authorization']=='Bearer test-token' and 'secret-key' not in request.headers
        body=json.loads(request.content)
        if body['method']=='notifications/initialized':return httpx.Response(202)
        if body['method']=='initialize':value={'protocolVersion':'2025-03-26'}
        else:
            calls.append(body['params']);value={'structuredContent':response()}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':value})
    with TrendClient('test-token',httpx.MockTransport(handler)) as client:
        assert client.call('get_asin_info_trends',{'asin':ASIN})['cost_credits']==3
        with pytest.raises(ResearchError):client.call('not_allowed',{})
    assert len(calls)==1


def test_bsr_and_price_shapes_do_not_accept_malformed_observations(accounts):
    client,_,engine,_=accounts;snapshot=create_snapshot(client).json()
    for kind in ('info','bsr'):
        submit(client,snapshot,kind=kind)
        Fake.result=response(kind)
        if kind=='info': Fake.result['data']['trends'][0]['priceDistribution']['coupon']='bad'
        else: Fake.result['data']['trends'][0]['values'][0]['rank']=-1
        process_trend_one(engine,Fake)
        saved=next(j for j in client.get(path(snapshot)).json()['items'] if j['kind']==kind)
        assert saved['status']=='unknown' and saved['cost_credits']==3
