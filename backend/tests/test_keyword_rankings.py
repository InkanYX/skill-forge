import copy
import csv
import io
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import AdminSetting, AdminUsage, UserAccount
from app.keyword_rankings import KeywordClient, KeywordPage, KeywordSnapshot, KeywordWorker, process_keyword_one, rank_position
from app.sellersprite import ResearchError
from test_auth import accounts, member

ASIN = 'B012345678'


def submit(client, **options):
    return client.post('/api/keyword-rankings/queries', json={
        'request_id': str(uuid4()), 'asin': ASIN, 'marketplace': 'US', 'accept_cost': True,
        'provider': 'sellersprite', 'data_range': 'LAST_30_DAYS', **options})


def detail(client, value):
    return client.get('/api/keyword-rankings/snapshots/'+value['id'])


def more(client, value, cursor=50, **options):
    return client.post('/api/keyword-rankings/snapshots/'+value['id']+'/pages', json={
        'request_id': str(uuid4()), 'cursor': cursor, 'accept_cost': True, **options})


def result(cursor=0, natural=35):
    return {'dataRange': 'LAST_30_DAYS', 'dataMonth': None, 'snapshotTime': '2026-12-02T01:00:00Z',
        'periodStart': '2026-11-02T01:00:00Z', 'periodEnd': '2026-12-02T01:00:00Z',
        'items': [{'keyword': 'garden shelter' if cursor == 0 else 'camping roof', 'searchVolume': 10000,
            'trafficShare': .9, 'bestRank': 1, 'bestAdRank': 2, 'trafficWordTypes': ['ORGANIC','ADS'],
            'updatedTime': '2026-12-01T01:00:00Z', 'matchedAsins': [
                {'asin': 'B099999999', 'rank': 1, 'adRank': 2},
                {'asin': ASIN, 'rank': natural, 'adRank': None, 'trafficShare': .12, 'adRankTime': None}]}],
        'page': {'cursor': cursor, 'size': 50, 'hasMore': cursor == 0, **({'nextCursor': 50} if cursor == 0 else {})},
        'summary': {'allAnalyzed': True, 'keywordCount': 51},
        'billing': {'chargedUnits': 2, 'remainingUnits': 98}}


class Fake:
    calls = []
    failure = None
    response = None
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def call(self, name, arguments):
        self.calls.append((name, arguments))
        if self.failure: raise self.failure
        return copy.deepcopy(self.response if self.response is not None else result(arguments['page']['cursor']))


@pytest.fixture(autouse=True)
def setup_client(monkeypatch):
    monkeypatch.setattr('app.keyword_rankings.shared_key', lambda: 'fake-key')
    Fake.calls, Fake.failure, Fake.response = [], None, None


def test_async_idempotency_cache_and_real_asin_rank(accounts):
    client, _, engine, _ = accounts
    rid = str(uuid4())
    first = submit(client, request_id=rid).json()
    assert first['status'] == 'queued' and not Fake.calls
    assert submit(client, request_id=rid).json()['id'] == first['id']
    assert submit(client, refresh=True).json()['id'] == first['id']
    assert submit(client, request_id=rid, marketplace='DE').status_code == 409
    assert process_keyword_one(engine, Fake)
    assert not process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['status'] == 'succeeded' and view['loaded_count'] == 1 and view['next_cursor'] == 50
    assert view['items'][0]['natural_rank'] == 35 and view['items'][0]['ad_rank'] is None
    assert view['items'][0]['traffic_share'] == .12
    assert view['pages'][0]['billing'] == {'chargedUnits': 2, 'remainingUnits': 98}
    assert submit(client).json()['cache_hit'] is True
    assert len(Fake.calls) == 1
    name, args = Fake.calls[0]
    assert name == 'keyword_asin_list' and args['asins'] == [ASIN]
    assert args['variationScope'] == 'CURRENT' and args['dataRange'] == 'LAST_30_DAYS' and 'month' not in args
    assert submit(client, refresh=True).json()['id'] != first['id']


def test_automatic_team_history_is_read_only_and_mine_stays_personal(accounts):
    admin, app, engine, _ = accounts
    alice, _ = member(accounts, 'alice'); bob, _ = member(accounts, 'bob')
    first = submit(alice).json(); process_keyword_one(engine, Fake)
    assert first['shared'] is True
    with Session(engine) as session:
        session.get(KeywordSnapshot, first['id']).shared = False  # Legacy unshared history.
        session.commit()
    for client in (admin, bob):
        assert client.get('/api/keyword-rankings/snapshots').json()['items'] == []
        team = client.get('/api/keyword-rankings/snapshots?scope=team').json()['items']
        assert len(team) == 1 and team[0]['id'] == first['id'] and team[0]['shared'] is True
        for suffix in ('', '/export', '/compare/'+first['id']):
            assert client.get('/api/keyword-rankings/snapshots/'+first['id']+suffix).status_code == 200
    path = '/api/keyword-rankings/snapshots/'+first['id']+'/sharing'
    assert alice.put(path,json={'shared':True}).json()['shared']
    assert len(bob.get('/api/keyword-rankings/snapshots?scope=team').json()['items']) == 1
    assert detail(bob, first).json()['can_edit'] is False
    assert bob.get('/api/keyword-rankings/snapshots/'+first['id']+'/export').status_code == 200
    assert bob.put(path,json={'shared':False}).status_code == 404
    assert more(bob, first).status_code == 404
    second = submit(bob).json()
    assert second['id'] != first['id']  # Paid queries and caches remain account-owned.
    assert [v['id'] for v in bob.get('/api/keyword-rankings/snapshots').json()['items']] == [second['id']]
    assert len(alice.get('/api/keyword-rankings/snapshots?scope=team').json()['items']) == 2
    assert alice.put(path,json={'shared':False}).status_code == 409
    assert detail(bob, first).status_code == 200
    assert TestClient(app).get('/api/keyword-rankings/snapshots').status_code == 401
    assert TestClient(app).get('/api/keyword-rankings/snapshots?scope=team').status_code == 401
    assert TestClient(app).get('/api/keyword-rankings/snapshots/'+first['id']).status_code == 401
    assert alice.post('/api/keyword-rankings/queries',json={},headers={'Origin':'https://evil.invalid'}).status_code == 403


def test_only_explicit_ordered_pages_no_auto_pagination(accounts):
    client, _, engine, _ = accounts
    first = submit(client).json()
    assert more(client, first).status_code == 409
    process_keyword_one(engine, Fake)
    assert not process_keyword_one(engine, Fake) and len(Fake.calls) == 1
    assert more(client, first, cursor=100).status_code == 409
    assert more(client, first, accept_cost=False).status_code == 422
    rid = str(uuid4())
    assert more(client, first, request_id=rid).json()['status'] == 'queued'
    assert more(client, first, request_id=rid).json()['cache_hit']
    process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['loaded_count'] == 2 and view['loaded_pages'] == 2 and view['next_cursor'] is None
    assert len(Fake.calls) == 2
    assert not process_keyword_one(engine, Fake)
    assert more(client, first, cursor=3000).status_code == 422


def test_uncertain_never_retries_and_requires_owner_verification(accounts):
    client, _, engine, _ = accounts
    other, _ = member(accounts)
    first = submit(client).json()
    Fake.failure = ResearchError('超时，可能已扣费', uncertain=True)
    process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['status'] == 'unknown'
    assert submit(client, refresh=True).json()['id'] == first['id']
    assert not process_keyword_one(engine, Fake) and len(Fake.calls) == 1
    endpoint = '/api/keyword-rankings/pages/'+view['pages'][0]['id']+'/resolve'
    assert other.post(endpoint,json={'checked_provider':True}).status_code == 404
    assert client.post(endpoint,json={'checked_provider':False}).status_code == 422
    assert client.post(endpoint,json={'checked_provider':True}).json()['status'] == 'failed'
    assert submit(client, refresh=True).json()['id'] != first['id']


def test_retry_failed_second_page_keeps_snapshot_and_first_page(accounts):
    client, _, engine, _ = accounts
    first = submit(client).json(); process_keyword_one(engine, Fake)
    more(client, first); Fake.failure = ResearchError('权限拒绝', auth=True); process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['status'] == 'failed' and view['loaded_count'] == 1 and view['next_cursor'] == 50
    Fake.failure = None
    assert more(client, first).json()['id'] == first['id']
    process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['status'] == 'succeeded' and view['loaded_count'] == 2 and len(view['pages']) == 3


def test_comparison_uses_loaded_snapshot_not_missing_rank_zero(accounts):
    client, _, engine, _ = accounts
    first = submit(client).json(); process_keyword_one(engine, Fake); more(client,first); process_keyword_one(engine,Fake)
    second = submit(client, refresh=True).json(); Fake.response = result(natural=18); process_keyword_one(engine, Fake)
    response = client.get('/api/keyword-rankings/snapshots/'+second['id']+'/compare/'+first['id'])
    assert response.status_code == 200
    rows = response.json()['items']
    assert rows[0]['natural_rank_change'] == 17 and rows[0]['ad_rank_change'] is None
    assert rows[0]['updated_at_before'] == '2026-12-01T01:00:00Z'
    assert rows[0]['updated_at_after'] == '2026-12-01T01:00:00Z'
    assert rows[0]['ad_rank_at_after'] is None
    assert rows[1]['observation'] == 'missing' and rows[1]['natural_rank_after'] is None
    third = submit(client, marketplace='DE').json()
    assert client.get('/api/keyword-rankings/snapshots/'+third['id']+'/compare/'+first['id']).status_code == 422


def test_validation_and_month_parameter_mapping(accounts):
    client, _, engine, _ = accounts
    for options in ({'asin':'bad'}, {'marketplace':'ZZ'}, {'accept_cost':False}, {'month':'2026-11'},
                    {'data_range':'MONTH','month':'2099-01'}):
        assert submit(client, **options).status_code == 422
    value = submit(client, data_range='MONTH',month='2026-10',traffic_type='ADS').json()
    Fake.response = result(); Fake.response.update(dataRange='MONTH', dataMonth='202610')
    process_keyword_one(engine, Fake)
    args = Fake.calls[0][1]
    assert args['month'] == '202610' and args['trafficWordType'] == ['ADS']
    assert detail(client,value).json()['data_month'] == '202610'


def test_malformed_result_keeps_billing_and_empty_coverage_not_zero(accounts):
    client, _, engine, _ = accounts
    first = submit(client).json()
    Fake.response = {'billing': {'chargedUnits': 1}}
    process_keyword_one(engine, Fake)
    view = detail(client, first).json()
    assert view['status'] == 'unknown' and view['pages'][0]['billing'] == {'chargedUnits':1}
    second = submit(client,marketplace='DE').json()
    Fake.response = result(); Fake.response['items'] = []; Fake.response['summary'] = {'allAnalyzed': False}
    Fake.response['page'] = {'hasMore': False}; process_keyword_one(engine, Fake)
    view = detail(client,second).json()
    assert view['status'] == 'succeeded' and view['items'] == [] and not view['summary']['allAnalyzed']


def test_export_utf8_and_formula_injection(accounts):
    client, _, engine, _ = accounts
    value = submit(client).json(); Fake.response = result()
    Fake.response['items'][0]['keyword'] = '=HYPERLINK("malicious")'
    process_keyword_one(engine, Fake)
    response = client.get('/api/keyword-rankings/snapshots/'+value['id']+'/export')
    assert response.status_code == 200 and response.text.startswith('\ufeff')
    assert "'=HYPERLINK" in response.text and '关键词' in response.text and 'no-store' in response.headers['cache-control']


def test_position_conversion_and_export_preserve_rank_time_meanings(accounts):
    assert [rank_position(v) for v in (1, 19, 48, 49, 97, None, 0)] == ['P1-1', 'P1-19', 'P1-48', 'P2-1', 'P3-1', '', '']
    client, _, engine, _ = accounts
    value = submit(client).json()
    Fake.response = result(natural=49)
    Fake.response['items'][0]['matchedAsins'][1].update(adRank=5, adRankTime='2026-11-30T01:00:00Z')
    process_keyword_one(engine, Fake)
    endpoint = '/api/keyword-rankings/snapshots/'+value['id']+'/export'
    rows = list(csv.DictReader(io.StringIO(client.get(endpoint).text.lstrip('\ufeff'))))
    assert rows[0]['自然位置（来源实际坐标）'] == '来源未提供'
    assert rows[0]['自然排名'] == '49' and rows[0]['广告排名'] == '5'
    assert rows[0]['广告位置（来源实际坐标）'] == '来源未提供'
    assert rows[0]['自然排名采集时间'] == ''
    assert rows[0]['数据来源'] == 'sellersprite'
    assert rows[0]['广告排名更新时间'] == '2026-11-30T01:00:00Z'
    assert rows[0]['关键词快照更新时间（非自然排名采集时间）'] == '2026-12-01T01:00:00Z'
    assert rows[0]['响应生成时间（非排名采集时间）'] == '2026-12-02T01:00:00Z'
    custom = list(csv.DictReader(io.StringIO(client.get(endpoint+'?results_per_page=24').text.lstrip('\ufeff'))))
    assert custom[0]['自然位置（来源实际坐标）'] == '来源未提供'
    assert client.get(endpoint+'?results_per_page=0').status_code == 422
    assert client.get(endpoint+'?results_per_page=201').status_code == 422


def test_quota_and_disabled_accounts_block_dispatch(accounts):
    client, _, engine, _ = accounts
    with Session(engine) as session:
        session.add(AdminSetting(id='policy', content=json.dumps({'global_daily_research':1}), revision=1));session.commit()
    first=submit(client).json();process_keyword_one(engine,Fake)
    second=submit(client,refresh=True).json();process_keyword_one(engine,Fake)
    assert detail(client,second).json()['status']=='failed' and len(Fake.calls)==1
    with Session(engine) as session:
        assert len(list(session.scalars(select(AdminUsage))))==1
    other,user=member(accounts)
    third=submit(other).json()
    with Session(engine) as session:
        session.get(UserAccount,user['id']).is_active=False;session.commit()
    process_keyword_one(engine,Fake)
    assert len(Fake.calls)==1
    with Session(engine) as session:
        assert session.scalar(select(KeywordPage).where(KeywordPage.snapshot_id==third['id'])).status=='failed'


def test_restart_retains_paid_request_protection(accounts,monkeypatch):
    client,_,engine,_=accounts
    value=submit(client).json()
    with Session(engine) as session:
        session.scalar(select(KeywordPage)).status='running';session.commit()
    worker=KeywordWorker(engine);worker.start();worker.stop()
    assert detail(client,value).json()['status']=='unknown'
    assert submit(client,refresh=True).json()['id']==value['id']


def test_rpc_uses_fixed_endpoint_and_keyword_tool_without_exposing_key():
    calls=[]
    def handler(request):
        assert str(request.url)=='https://mcp.sellersprite.com/v2/mcp'
        assert request.headers['secret-key']=='test-key'
        body=json.loads(request.content)
        if body['method']=='notifications/initialized':return httpx.Response(202)
        if body['method']=='initialize':value={'protocolVersion':'2025-03-26'}
        else:
            calls.append(body['params']);value={'structuredContent':result()}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':value})
    with KeywordClient('test-key',httpx.MockTransport(handler)) as client:
        assert client.call('keyword_asin_list',{'asins':[ASIN]})['billing']['chargedUnits']==2
    assert calls==[{'name':'keyword_asin_list','arguments':{'asins':[ASIN]}}]


def test_latest_archive_pagination_freezes_actual_month(accounts):
    client,_,engine,_=accounts
    value=submit(client,data_range='MONTH').json()
    Fake.response=result();Fake.response.update(dataRange='MONTH',dataMonth='202611')
    process_keyword_one(engine,Fake)
    more(client,value)
    Fake.response=result(50);Fake.response.update(dataRange='MONTH',dataMonth='202611')
    process_keyword_one(engine,Fake)
    assert Fake.calls[1][1]['month']=='202611'
    assert detail(client,value).json()['loaded_pages']==2
    second=submit(client,data_range='MONTH',refresh=True).json()
    Fake.response=result();Fake.response.update(dataRange='MONTH',dataMonth='202612')
    process_keyword_one(engine,Fake)
    assert client.get('/api/keyword-rankings/snapshots/'+second['id']+'/compare/'+value['id']).status_code==422


def test_wrong_month_and_invalid_cursor_do_not_mix_into_snapshot(accounts):
    client,_,engine,_=accounts
    value=submit(client,data_range='MONTH',month='2026-10').json()
    Fake.response=result();Fake.response.update(dataRange='MONTH',dataMonth='202611')
    process_keyword_one(engine,Fake)
    assert detail(client,value).json()['status']=='unknown'
    assert detail(client,value).json()['loaded_count']==0
    other=submit(client,marketplace='DE').json()
    Fake.response=result();Fake.response['page']['nextCursor']=0
    process_keyword_one(engine,Fake)
    assert detail(client,other).json()['status']=='unknown'
