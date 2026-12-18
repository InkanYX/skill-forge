import copy
import csv
import io
import json
from uuid import uuid4

import httpx
import pytest

from app.keyword_rankings import process_keyword_one, Submission
from app.sellersprite import ResearchError
from app.xiyou_keyword_positions import adapt, arguments, PositionClient
from test_auth import accounts
from test_keyword_rankings import ASIN, Fake, detail, more, submit, setup_client


CONFIG = {'asin': ASIN, 'marketplace': 'US', 'provider': 'xiyou',
          'data_range': 'LAST_7_DAYS', 'month': '', 'traffic_type': 'ALL'}
OBSERVED = '2026-12-08T15:09:30-08:00'


def response(total=1):
    return {'status': 200, 'cost_credits': 1, 'data': {'total': total, 'list': [{
        'country': 'US', 'searchTerm': 'carport', 'ranks': [
            {'page': 3, 'pageRank': 42, 'position': 'or', 'rankTime': OBSERVED, 'totalRank': 138},
            {'page': 1, 'pageRank': 6, 'position': 'sp', 'rankTime': OBSERVED, 'totalRank': 6},
            {'page': 2, 'position': 'sor', 'rankTime': OBSERVED},
            {'page': 1, 'pageRank': 2, 'position': 'sb', 'rankTime': OBSERVED},
            {'page': 2, 'pageRank': 1, 'position': 'sbv', 'rankTime': OBSERVED}],
        'trafficSummary': {'trafficRatio': {'total': .414894}}}]}}


def xiyou_submit(client, **options):
    return submit(client, provider='xiyou', data_range='LAST_7_DAYS', **options)


def test_source_coordinates_are_not_derived_from_total_rank():
    item = adapt(response(), CONFIG, 0)['items'][0]
    assert item['positions'][0] == {'type': 'or', 'page': 3, 'index': 42, 'rank': 138, 'observed_at': OBSERVED}
    assert item['positions'][2]['page'] == 2 and item['positions'][2]['index'] is None
    assert item['matchedAsins'][0]['rank'] == 138
    assert item['matchedAsins'][0]['adRank'] == 6
    assert item['naturalRankTime'] == OBSERVED
    assert 'searchVolume' not in item


def test_default_queries_use_xiyou_and_recent_seven_days():
    config = Submission(asin=ASIN, marketplace='US', request_id=uuid4())
    assert config.provider == 'xiyou' and config.data_range == 'LAST_7_DAYS'
    assert arguments(CONFIG, 50)['page'] == 2
    assert arguments(CONFIG, 0)['page_size'] == 50
    assert 'filters' not in arguments(CONFIG, 0)
    assert arguments(CONFIG | {'traffic_type': 'ADS'}, 0)['filters'][0]['filter'] == ['sp', 'sb', 'sbv', 'sor']
    assert arguments(CONFIG | {'traffic_type': 'ORGANIC'}, 0)['filters'][0]['filter'] == ['or', 'ac', 'oor']


def test_worker_dispatch_cache_isolation_export_and_comparison(accounts):
    client, _, engine, _ = accounts
    old = submit(client).json()
    process_keyword_one(engine, Fake)
    current = xiyou_submit(client).json()
    assert current['id'] != old['id']
    Fake.response = response()
    assert process_keyword_one(engine, Fake)
    view = detail(client, current).json()
    assert view['provider'] == 'xiyou' and view['loaded_count'] == 1 and view['status'] == 'succeeded'
    assert view['items'][0]['positions'][0]['index'] == 42
    assert view['items'][0]['natural_rank_at'] == OBSERVED
    assert view['source_time'] is None and view['items'][0]['updated_at'] is None
    assert view['pages'][0]['cost_credits'] == 1 and view['pages'][0]['billing'] is None
    name, args = Fake.calls[-1]
    assert name == 'get_asin_keywords' and args['asin'] == ASIN and args['country'] == 'US'
    assert args['page'] == 1 and args['page_size'] == 50 and 'dataRange' not in args
    assert args['user_task'] == '这个位置信息的获取应该从西柚mcp去获取，修正一下'
    assert xiyou_submit(client).json()['id'] == current['id']
    endpoint = '/api/keyword-rankings/snapshots/' + current['id']
    assert client.get(endpoint + '/compare/' + old['id']).status_code == 422
    exported = list(csv.DictReader(io.StringIO(client.get(endpoint + '/export').text.lstrip('\ufeff'))))[0]
    assert exported['数据来源'] == 'xiyou'
    assert 'OR P3-42' in exported['自然位置（来源实际坐标）']
    assert exported['自然排名采集时间'] == OBSERVED
    assert all(v in exported['广告位置（来源实际坐标）'] for v in ('SP P1-6', 'SOR 第2页·页内位置未提供', 'SB P1-2', 'SBV P2-1'))
    assert 'P3-42' in client.get(endpoint + '/export?results_per_page=1').text
    second = xiyou_submit(client, refresh=True).json()
    Fake.response = response()
    Fake.response['data']['list'][0]['ranks'][0].update(page=2, pageRank=19, totalRank=67)
    process_keyword_one(engine, Fake)
    compared = client.get('/api/keyword-rankings/snapshots/' + second['id'] + '/compare/' + current['id']).json()
    assert compared['provider'] == 'xiyou'
    assert compared['items'][0]['positions_before'][0]['index'] == 42
    assert compared['items'][0]['positions_after'][0]['index'] == 19
    assert compared['items'][0]['natural_rank_change'] == 71


def test_manual_pagination_loads_source_total_without_seller_fallback(accounts):
    client, _, engine, _ = accounts
    current = xiyou_submit(client).json()
    Fake.response = response(51)
    template = Fake.response['data']['list'][0]
    Fake.response['data']['list'] = [copy.deepcopy(template) | {'searchTerm': f'carport {i}'} for i in range(50)]
    process_keyword_one(engine, Fake)
    view = detail(client, current).json()
    assert view['loaded_count'] == 50 and view['next_cursor'] == 50
    assert not process_keyword_one(engine, Fake)
    more(client, current)
    Fake.response = response(51)
    process_keyword_one(engine, Fake)
    view = detail(client, current).json()
    assert view['loaded_count'] == 51 and view['next_cursor'] is None
    assert Fake.calls[-1][0] == 'get_asin_keywords' and Fake.calls[-1][1]['page'] == 2


@pytest.mark.parametrize('raw', [None, [], {}, {'status': 200, 'data': {'list': [], 'total': True}},
    {'status': 200, 'data': {'list': [], 'total': 51}}])
def test_malformed_or_incomplete_pages_are_never_silently_accepted(raw):
    with pytest.raises(ResearchError):
        adapt(raw, CONFIG, 0)


def test_monthly_uses_actual_query_period_and_preserves_zero_credit_empty_result(accounts):
    client, _, engine, _ = accounts
    config = CONFIG | {'data_range': 'MONTH', 'month': '2026-11'}
    args = arguments(config, 0)
    assert args['start_month'] == args['end_month'] == '2026-11'
    current = submit(client, provider='xiyou', data_range='MONTH', month='2026-11').json()
    Fake.response = {'status': 200, 'cost_credits': 0, 'data': {'total': 0, 'list': [],
        'queryPeriod': {'startMonth': '2026-11', 'endMonth': '2026-11', 'granularity': 'monthly'}}}
    process_keyword_one(engine, Fake)
    view = detail(client, current).json()
    assert Fake.calls[-1][0] == 'get_asin_keywords_monthly'
    assert view['status'] == 'succeeded' and view['data_month'] == '202611'
    assert view['pages'][0]['cost_credits'] == 0 and view['loaded_count'] == 0
    Fake.response['data']['queryPeriod']['startMonth'] = '2026-10'
    with pytest.raises(ResearchError): adapt(Fake.response, config, 0)


def test_invalid_paid_response_retains_cost_and_never_auto_retries(accounts):
    client, _, engine, _ = accounts
    current = xiyou_submit(client).json()
    Fake.response = response(51)  # A short nonfinal page cannot be skipped.
    process_keyword_one(engine, Fake)
    view = detail(client, current).json()
    assert view['status'] == 'unknown' and view['loaded_count'] == 0
    assert view['pages'][0]['cost_credits'] == 1
    assert not process_keyword_one(engine, Fake) and len(Fake.calls) == 1


def test_rpc_calls_xiyou_with_server_credential_and_original_tool_name():
    calls = []
    def handler(request):
        assert str(request.url) == 'https://mcp.xydc.com/mcp'
        assert request.headers['Authorization'] == 'Bearer test-key'
        assert 'secret-key' not in request.headers
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        if body['method'] == 'initialize': value = {'protocolVersion': '2025-03-26'}
        else:
            calls.append(body['params'])
            value = {'structuredContent': response()}
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': value})
    with PositionClient('test-key', httpx.MockTransport(handler)) as client:
        assert client.call('get_asin_keywords', arguments(CONFIG, 0))['cost_credits'] == 1
    assert calls[0]['name'] == 'get_asin_keywords'
