import copy
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.market_competitors import (COLLECTOR, TOOLS, CompetitorClient, TermReview, check_arguments,
                                    build_opportunities, competitor_report, process_competitor)
from app.market_insights import MarketQuery, now, query_view, process_market_one
from app.sellersprite import ResearchError
from app.admin_policy import QuotaExceeded
from test_auth import accounts, member
from test_market_insights import study

ASIN = 'B012345678'
ANCHOR = {'scope': {'country': 'US', 'inputAsin': ASIN, 'parentAsin': 'B098765432',
                    'includedVariationAsins': [ASIN], 'totalVariationCount': 1, 'truncated': False},
          'period': {'startDate': '2026-11-21', 'endDate': '2026-11-27', 'aggregation': 'period_summary'}}


class Fake:
    calls = []
    patch = {}
    campaign_total = 21
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def verify_tools(self, needed): return {name: {'type': 'object'} for name in needed}
    def call(self, name, args):
        self.calls.append((name, copy.deepcopy(args)))
        if name in self.patch:
            item = self.patch[name]
            if isinstance(item, Exception): raise item
            return item(args) if callable(item) else copy.deepcopy(item)
        cost, data = 1, {}
        if name == 'get_account_credit_quota':
            cost, data = 0, {'callable': True, 'totalAvailable': 1000, 'maxSingleCall': 100, 'accountStatus': 'ACTIVE'}
        elif name == 'get_asin_info':
            cost, data = 2, {'entities': [{'asin': ASIN, 'title': 'Steel carport', 'brand': 'Test', 'bulletPoint': ['Steel frame']}]}
        elif name == 'get_asin_traffic': data = {'entities': [{'asin': ASIN, 'organicTraffic': 0, 'advertisingTraffic': 23}]}
        elif name == 'get_parent_asin_ad_overview': cost, data = 5, copy.deepcopy(ANCHOR)
        elif name == 'get_parent_asin_ad_campaigns':
            cost = 5
            start = (args['page']-1)*20
            data = {**copy.deepcopy(ANCHOR), 'page': args['page'], 'total': self.campaign_total,
                    'hasMore': start+20 < self.campaign_total,
                    'campaigns': [{'id': str(i), 'type': 'sp', 'name': 'Campaign '+str(i), 'traffic': i} for i in range(start, min(start+20,self.campaign_total))]}
        elif name == 'get_asin_keywords': data = {'asin': ASIN, 'country': 'US', 'total': 2, 'page': args['page'], 'hasMore': False,
                                                'list': [{'searchTerm': 'steel carport'}, {'searchTerm': 'wooden gazebo'}]}
        elif name == 'get_asin_traffic_trends': data = {'asin': ASIN, 'country': 'US', 'dateRangeNotice': '7 days',
                                                     'trends': [{'date': f'2026-11-{i}', 'summaryTraffic': {'organic': 0, 'advertising': i}} for i in range(21,28)]}
        elif name == 'get_parent_asin_ad_campaign_detail': cost, data = 5, {**copy.deepcopy(ANCHOR), 'variations': [{'asin': ASIN, 'traffic': 0}]}
        elif name == 'get_parent_asin_ad_keywords': cost, data = 5, {**copy.deepcopy(ANCHOR), 'total': 1, 'page': args['page'], 'hasMore': False, 'keywords': [{'keyword': 'steel carport', 'adTraffic': 5}]}
        return {'status': 200, 'cost_credits': cost, 'data': data}


@pytest.fixture
def db(tmp_path):
    engine = make_engine('sqlite:///'+(tmp_path/'competitors.sqlite').as_posix())
    Base.metadata.create_all(engine)
    Fake.calls, Fake.patch, Fake.campaign_total = [], {}, 21
    yield engine
    engine.dispose()


def job(db, **overrides):
    identifier = str(uuid4())
    config = {'asin': ASIN, 'country': 'US', 'mode': 'overview', 'max_credits': 30, 'max_pages': 5,
              'user_task': '研究这款产品的词覆盖', 'campaign_id': '', 'campaign_type': '', **overrides}
    with Session(db) as session:
        row = MarketQuery(id=identifier, study_id=str(uuid4()), owner_id='local', request_id=str(uuid4()),
                          active_key=identifier, cache_key=identifier, provider='xiyou', section='competitor', tool=COLLECTOR,
                          arguments=json.dumps(config), result='{}', status='queued', error='', created_at=now(), updated_at=now())
        session.add(row); session.commit()
    return identifier


def view(db, identifier):
    with Session(db) as session: return query_view(session.get(MarketQuery, identifier))


def test_overview_queue_dispatch_billing_and_scope(db):
    identifier = job(db)
    assert process_market_one(db, {'competitor': Fake})
    q = view(db, identifier)
    assert q['status'] == 'succeeded', q['error']
    assert q['result']['cost_credits'] == 8 and len(q['result']['calls']) == 3
    assert q['result']['modules']['overview'] == ANCHOR
    assert all(c['status'] == 'succeeded' for c in q['result']['calls'])
    report = competitor_report('研究', q)
    assert any('自然得分 0' in f['observation'] for f in report['findings'])
    assert all('#/result/' in ref for f in report['findings'] for ref in f['evidence_refs'])
    assert not process_market_one(db, {'competitor': Fake})


def test_deep_pagination_complete_and_actual_dates(db):
    identifier = job(db, mode='deep')
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == 'succeeded', q['error']
    assert q['result']['coverage']['campaigns']['received'] == 21
    assert q['result']['coverage']['keywords']['complete']
    assert q['result']['coverage']['trend']['complete']
    assert q['result']['cost_credits'] == 20
    trend = next(args for name, args in Fake.calls if name == 'get_asin_traffic_trends')
    assert trend['start_date'] == ANCHOR['period']['startDate']


def test_partial_limit_preserves_other_modules_resume_reuses_paid_calls(db):
    identifier = job(db, mode='deep', max_pages=1)
    process_competitor(db, identifier, Fake)
    first = view(db, identifier)
    assert first['status'] == 'partial' and first['result']['coverage']['campaigns']['received'] == 20
    assert first['result']['coverage']['keywords']['complete'] and first['result']['modules']['trend']
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        config = json.loads(row.arguments); config['max_pages'] = 2
        row.arguments = json.dumps(config); session.commit()
    paid_before = len([n for n,a in Fake.calls if n != 'get_account_credit_quota'])
    process_competitor(db, identifier, Fake)
    assert view(db, identifier)['status'] == 'succeeded'
    assert len([n for n,a in Fake.calls if n != 'get_account_credit_quota']) == paid_before+1
    assert view(db, identifier)['result']['cost_credits'] == 20


@pytest.mark.parametrize('failure', ['cost_missing', 'timeout', 'business_error', 'scope', 'quota', 'trend', 'duplicate'])
def test_safety_and_incomplete_evidence(db, failure):
    if failure == 'cost_missing': Fake.patch['get_asin_info'] = {'status': 200, 'data': {'entities': []}}
    if failure == 'timeout': Fake.patch['get_asin_info'] = ResearchError('timeout', uncertain=True)
    if failure == 'business_error': Fake.patch['get_asin_info'] = {'status': 400, 'cost_credits': 2, 'data': {'error': True}}
    if failure == 'scope': Fake.patch['get_parent_asin_ad_overview'] = {'status': 200, 'cost_credits': 5, 'data': {**copy.deepcopy(ANCHOR), 'scope': {'inputAsin': 'B000000000'}}}
    if failure == 'quota': Fake.patch['get_account_credit_quota'] = {'status': 200, 'cost_credits': 0, 'data': {'callable': False}}
    if failure == 'trend': Fake.patch['get_asin_traffic_trends'] = {'status': 200, 'cost_credits': 1, 'data': {'asin': ASIN, 'country': 'US', 'trends': [{'date': '2026-01-01'}]}}
    if failure == 'duplicate':
        def repeated(args):
            data = {**copy.deepcopy(ANCHOR), 'page': args['page'], 'total': 21, 'hasMore': True,
                    'campaigns': [{'id': 'duplicate', 'type': 'sp'}, {'id': 'duplicate', 'type': 'sp'}]}
            return {'status': 200, 'cost_credits': 5, 'data': data}
        Fake.patch['get_parent_asin_ad_campaigns'] = repeated
    identifier = job(db, mode='deep' if failure in ('trend','duplicate') else 'overview')
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == ('unknown' if failure in ('cost_missing','timeout') else 'partial'), q
    assert not q['result']['complete']
    if failure == 'business_error': assert q['result']['cost_credits'] == 2
    if failure == 'quota': assert len(Fake.calls) == 1
    if failure == 'scope': assert 'overview' not in q['result']['modules']
    if failure == 'trend': assert 'trend' not in q['result']['modules']
    if failure == 'duplicate': assert q['result']['coverage']['keywords']['complete']
    if failure in ('cost_missing', 'timeout'):
        count = len(Fake.calls); process_competitor(db, identifier, Fake)
        assert len(Fake.calls) == count


def test_quota_rejection_does_not_leave_pending_billable_entry(db, monkeypatch):
    def denied(*args): raise QuotaExceeded('daily limit')
    monkeypatch.setattr('app.market_competitors.reserve_attempt', denied)
    identifier = job(db)
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == 'partial' and q['result']['calls'][0]['status'] == 'failed'
    assert len(Fake.calls) == 1


def test_budget_and_successful_response_reuse(db):
    identifier = job(db, mode='deep', max_credits=8)
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == 'partial' and q['result']['cost_credits'] == 8
    assert len(Fake.calls) == 4


def test_campaign_separate_scope_and_explicit_zero(db):
    identifier = job(db, mode='campaign', anchor=copy.deepcopy(ANCHOR), campaign_id='actual-id', campaign_type='sbv')
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == 'succeeded' and q['result']['cost_credits'] == 10
    assert q['result']['coverage']['campaign_keywords']['complete']
    assert all(a.get('campaign_id') == 'actual-id' and a['campaign_type'] == 'sbv' for n,a in Fake.calls if n != 'get_account_credit_quota')
    assert any('目标子体贡献 0' in f['observation'] for f in competitor_report('test', q)['findings'])


def test_opportunities_require_observed_terms_facts_and_basis(db):
    identifier = job(db, mode='deep')
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    product = {'facts': 'Steel carport', 'title': 'My carport'}
    with pytest.raises(HTTPException): build_opportunities(q, [TermReview(keyword='invented')], product)
    with pytest.raises(HTTPException): build_opportunities(q, [TermReview(keyword='steel carport', relevance='relevant')], product)
    with pytest.raises(HTTPException): build_opportunities(q, [TermReview(keyword='steel carport'),TermReview(keyword='STEEL CARPORT')], product)
    result = build_opportunities(q, [TermReview(keyword='steel carport', relevance='relevant', basis='Steel frame', own_coverage='missing'),
                                       TermReview(keyword='wooden gazebo', relevance='unrelated', basis='Product has steel structure')], product)
    assert result['items'][0]['own_performance'] is None
    assert '补充自家' in result['items'][0]['action'] and result['items'][1]['action'] == '排除不相关'
    assert result['phrase_counts'][0]['selected_keyword_count'] == 1


def test_tool_error_keeps_business_fee_envelope():
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        result = {'protocolVersion': '2025-03-26'} if body['method'] == 'initialize' else {'isError': True, 'structuredContent': {'status': 400, 'cost_credits': 2, 'data': {'error': True}}}
        return httpx.Response(200, json={'id': body['id'], 'result': result})
    with CompetitorClient('test-key', httpx.MockTransport(handler)) as client:
        result = client.call('get_asin_info', {'asins': [ASIN], 'country': 'US'})
    assert result['cost_credits'] == 2 and result['status'] == 'tool_error'


def test_routes_idempotency_sharing_resume_and_report(accounts, monkeypatch):
    admin, _, engine, _ = accounts
    monkeypatch.setattr('app.market_insights.xiyou_key', lambda: 'configured')
    project = study(admin)
    path = '/api/market-insights/studies/'+project['id']
    body = {'request_id': str(uuid4()), 'asin': ASIN, 'mode': 'deep', 'max_credits': 8, 'max_pages': 1, 'user_task': '研究产品', 'accept_cost': True}
    assert admin.post(path+'/competitors', json={**body, 'accept_cost': False}).status_code == 422
    response = admin.post(path+'/competitors', json=body)
    assert response.status_code == 200, response.text
    q = response.json()
    assert admin.post(path+'/competitors', json=body).json()['id'] == q['id']
    Fake.calls, Fake.patch, Fake.campaign_total = [], {}, 21
    process_market_one(engine, {'competitor': Fake})
    other, _ = member(accounts)
    assert other.get(path+'/competitors').json()[0]['id'] == q['id']
    assert other.post('/api/market-insights/queries/'+q['id']+'/resume-competitor', json={'max_credits':30,'max_pages':5,'accept_cost':True}).status_code == 403
    assert admin.post('/api/market-insights/queries/'+q['id']+'/resume-competitor', json={'max_credits':30,'max_pages':5,'accept_cost':True}).status_code == 200
    process_market_one(engine, {'competitor': Fake})
    terms = [{'keyword':'steel carport','relevance':'relevant','basis':'steel frame','own_coverage':'missing'}]
    op = {'request_id':str(uuid4()),'source_id':q['id'],'product_facts':'steel frame','terms':terms}
    assert admin.post(path+'/opportunities',json=op).status_code == 422
    saved = admin.post(path+'/opportunities',json={**op,'confirm_team_share':True})
    assert saved.status_code == 200, saved.text
    report = other.get(path+'/competitor-report',params={'source_id':q['id'],'opportunity_id':saved.json()['id'],'category_id':'1:2:3'})
    assert report.status_code == 200 and report.json()['market_report']['missing']
    assert len(report.json()['sources']) == 2
    invalid = admin.post(path+'/competitors',json={**body,'request_id':str(uuid4()),'mode':'campaign','source_id':q['id'],'campaign_id':'fake-id','campaign_type':'sp'})
    assert invalid.status_code == 422

    # Personal product facts are not readable through team research until explicitly shared.
    from app.database import CreationProject, CreationDocument
    owner = admin.get('/api/auth/me').json()['user']['id']
    product_id, document_id = str(uuid4()), str(uuid4())
    with Session(engine) as session:
        session.add(CreationProject(id=product_id, owner_id=owner, title='Private product', kind='product',
                    content=json.dumps({'active': {'analysis': document_id}}), created_at=now(), updated_at=now()))
        session.add(CreationDocument(id=document_id, project_id=product_id, stage='analysis', version=1,
                    content=json.dumps({'facts':'confirmed steel frame'}), confirmed_at=now(), created_at=now()))
        session.commit()
    assert any(p['id'] == product_id for p in admin.get('/api/market-insights/competitor-products').json())
    assert not other.get('/api/market-insights/competitor-products').json()
    product_op = {**op, 'request_id':str(uuid4()), 'product_id':product_id, 'confirm_team_share':True}
    assert other.post(path+'/opportunities',json=product_op).status_code == 404
    shared = admin.post(path+'/opportunities',json=product_op)
    assert shared.status_code == 200, shared.text
    assert shared.json()['result']['product']['document_id'] == document_id
    assert other.get('/api/market-insights/queries/'+shared.json()['id']).json()['result']['product']['facts'] == 'confirmed steel frame'


def test_runtime_schema_rejection_precedes_paid_request(db):
    class Changed(Fake):
        def verify_tools(self, needed):
            return {name: {'type':'object','required':['unexpected_new_parameter']} for name in needed}
    identifier = job(db)
    process_competitor(db, identifier, Changed)
    q = view(db, identifier)
    assert q['status'] == 'partial' and not q['result']['calls']
    assert [n for n,a in Fake.calls] == ['get_account_credit_quota']


def test_live_tool_discovery_pages_and_missing_capabilities():
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        if body['method'] == 'initialize': result = {'protocolVersion':'2025-03-26'}
        else:
            assert body['method'] == 'tools/list'
            result = ({'tools':[{'name':'get_asin_info','inputSchema':{'type':'object'}}]} if body['params'].get('cursor') else
                      {'tools':[{'name':'get_account_credit_quota','inputSchema':{'type':'object'}}],'nextCursor':'page2'})
        return httpx.Response(200,json={'id':body['id'],'result':result})
    with CompetitorClient('test-key',httpx.MockTransport(handler)) as client:
        assert len(client.verify_tools({'get_asin_info','get_account_credit_quota'})) == 2
        with pytest.raises(ResearchError): client.verify_tools(TOOLS)


def test_live_argument_contract_types_and_bounds():
    schema = {'type':'object','required':['cycle','page'], 'additionalProperties':False,
              'properties':{'page':{'type':'integer','minimum':1,'maximum':50},
                            'cycle':{'type':'object','required':['type'],'properties':{'type':{'type':'string','enum':['sp','sbv']}}}}}
    assert check_arguments({'page':1,'cycle':{'type':'sbv'}},schema)
    assert not check_arguments({'page':True,'cycle':{'type':'sp'}},schema)
    assert not check_arguments({'page':51,'cycle':{'type':'sp'}},schema)
    assert not check_arguments({'page':1,'cycle':{'type':'unknown'}},schema)
    assert not check_arguments({'page':1,'cycle':{},'extra':1},schema)


def test_business_auth_denial_stops_independent_followups(db):
    Fake.patch['get_parent_asin_ad_campaigns'] = {'status':403, 'cost_credits':0, 'data':{'error':True}}
    identifier = job(db, mode='deep')
    process_competitor(db, identifier, Fake)
    q = view(db, identifier)
    assert q['status'] == 'partial' and '权限拒绝' in q['error']
    assert not any(n in ('get_asin_keywords','get_asin_traffic_trends') for n,a in Fake.calls)
    assert q['result']['cost_credits'] == 8
