import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.joint_gap_retry import prepare, next_retry, call_key
from app.joint_research import process_joint
from app.market_insights import MarketQuery
from test_joint_research import CONFIG, ASIN, Seller, Xiyou, db, job, read, partial_completion
from test_auth import accounts
from test_joint_report_data import fixture


def gap(status='failed', response=None, diagnostic=None):
    return {'id': 'C005', 'provider': 'sellersprite', 'tool': 'asin_review_list',
        'status': status, 'arguments': {'marketplace': 'US', 'asin': ASIN, 'page': 1, 'size': 10},
        'created_at': (datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat(),
        'response': response if response is not None else {'error': {'code': 'NOT_FOUND'}, 'billing': {'chargedUnits': 0}},
        'diagnostic': diagnostic or {}}


CATALOGS = {'sellersprite': {'asin_review_list': {'inputSchema': {'type': 'object'}}}}


def test_prepare_keeps_success_and_queues_only_missing_once():
    result = fixture()
    old = gap()
    result['calls'].append(old)
    before = copy.deepcopy(result['calls'])
    prepare(result)
    assert result['gap_retry_candidates'] == ['C005']
    assert result['calls'] == before
    assert result.get('collection_round', 0) == 0
    assert next_retry(CONFIG, result, CATALOGS) == old
    retry = {**old, 'id': 'C006', 'gap_retry_of': old['id']}
    result['calls'].append(retry)
    prepare(result)
    assert result['gap_retry_candidates'] == []  # repeated Continue cannot loop


@pytest.mark.parametrize('call', [
    gap(status='unknown'), gap(status='pending'),
    gap(diagnostic={'http_status': 403}), gap(diagnostic={'rpc_code': -32602}),
    gap(response={'error': {'code': 401}, 'billing': {'chargedUnits': 0}}),
    gap(response={'error': {'message': 'quota exceeded'}, 'billing': {'chargedUnits': 0}}),
    gap(response={}), {**gap(), 'resolution': {'confirmed_at': 'old'}},
    gap(status='succeeded', response={'reviews': [{'star': 5, 'content': 'data'}], 'billing': {'chargedUnits': 1}}),
    gap(status='succeeded', response={'allStarsDone': False, 'reviews': [], 'billing': {'chargedUnits': 1}}),
])
def test_no_auth_schema_unknown_fees_successful_data_or_async_replays(call):
    result = {**fixture(), 'calls': [call]}
    prepare(result)
    assert not result['gap_retry_candidates']


def test_empty_success_is_retryable_but_zero_sales_is_valid():
    result = fixture()
    result['calls'].append(gap(status='succeeded', response={'reviews': [], 'billing': {'chargedUnits': 1}}))
    zero = {**gap(), 'id': 'C006', 'tool': 'asin_sales_trend', 'status': 'succeeded',
        'response': {'series': {'parentSales': [{'date': '2026-11', 'value': 0}]}, 'billing': {'chargedUnits': 1}}}
    result['calls'].append(zero)
    prepare(result)
    assert result['gap_retry_candidates'] == ['C005']


def test_rate_limit_waits_and_then_retries_without_fabricating_billing():
    call = gap(response={}, diagnostic={'error_type': 'rate_limit', 'retry_after_seconds': 60})
    call['created_at'] = datetime.now(timezone.utc).isoformat()
    result = {**fixture(), 'calls': [call]}
    prepare(result)
    assert next_retry(CONFIG, result, CATALOGS) is None
    call['created_at'] = (datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat()
    assert next_retry(CONFIG, result, CATALOGS) == call
    assert not call.get('billing')


def test_other_round_success_and_changed_sample_not_replayed():
    result = fixture()
    call = gap()
    result['calls'].append(call)
    prepare(result)
    assert next_retry(CONFIG, result, {'sellersprite': {}}) is None
    result['selected_asins'] = ['B999999999']
    assert next_retry(CONFIG, result, CATALOGS) is None
    result['selected_asins'] = [ASIN]
    result['calls'].append({**call, 'id': 'C006', 'key': call_key(call), 'status': 'succeeded',
        'response': {'reviews': [{'content': 'good'}], 'billing': {'chargedUnits': 1}}})
    prepare(result)
    assert not result['gap_retry_candidates']


def test_execution_retries_once_keeps_ledger_and_never_replays_again(db):
    identifier = job(db)
    result = fixture()
    result['phase'] = 'enrichment'
    for call in result['calls']: call['key'] = call_key(call)
    old = gap()
    old['key'] = call_key(old)
    result['calls'].append(old)
    prepare(result)
    class ReviewSeller(Seller):
        calls = []
        def catalog(self): return CATALOGS['sellersprite']
        def call(self, tool, args):
            self.calls.append((tool, args))
            return {'reviews': [{'star': 5, 'date': '2026-05-01', 'content': 'usable'}], 'billing': {'chargedUnits': 1}}
    def save(value):
        with Session(db) as session:
            row = session.get(MarketQuery, identifier)
            row.result = json.dumps(value)
            session.commit()
    save(result)
    process_joint(db, identifier, clients={'sellersprite': ReviewSeller, 'xiyou': Xiyou}, model=lambda *a: partial_completion())
    _, updated, error = read(db, identifier)
    assert not error
    assert len(ReviewSeller.calls) == 1
    assert updated['calls'][-1]['gap_retry_of'] == 'C005'
    assert updated['calls'][-1]['status'] == 'succeeded'
    assert updated['calls'][-2] == old
    assert updated['usage']['sellersprite'] == result['usage']['sellersprite']+1
    updated['phase'] = 'enrichment'; prepare(updated); save(updated)
    process_joint(db, identifier, clients={'sellersprite': ReviewSeller, 'xiyou': Xiyou}, model=lambda *a: partial_completion())
    assert len(ReviewSeller.calls) == 1


def test_continue_route_prepares_gaps_without_new_round_and_requires_existing_consent(accounts):
    admin, _, engine, _ = accounts
    identifier = job(engine)
    result = fixture()
    result.update(phase='enrichment', versions=[])
    result['calls'].append(gap())
    with Session(engine) as session:
        row = session.get(MarketQuery, identifier)
        row.status = 'partial'; row.result = json.dumps(result); row.active_key = None
        session.commit()
    base = '/api/market-insights/research/'+identifier+'/continue'
    assert admin.post(base, json={'action': 'continue', 'phase': 'enrichment'}).status_code == 422
    assert 'gap_retry_candidates' not in read(engine, identifier)[1]
    response = admin.post(base, json={'action': 'continue', 'phase': 'enrichment', 'accept_cost': True})
    assert response.status_code == 200, response.text
    _, updated, _ = read(engine, identifier)
    assert updated['gap_retry_candidates'] == ['C005']
    assert updated.get('collection_round', 0) == 0
    assert updated['calls'] == result['calls']
