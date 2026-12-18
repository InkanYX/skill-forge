"""Correct invalid routing once, before any source request or quota reservation."""
import json
import pytest
from sqlalchemy.orm import Session

from app.joint_research import collection_catalogs, selection_issue, process_joint, ENRICH_CONTRACT, selection_shape
from app.market_insights import MarketQuery
from test_joint_research import (db, job, read, execute, discovery, Seller, Xiyou, ASIN, OTHER)


def bad_call(provider='sellersprite', tool='keyword_aba_trend'):
    return {'call': {'provider': provider, 'tool': tool, 'arguments': {'secret': 'never-log-this-value'}}}


@pytest.mark.parametrize('invalid', [bad_call(), bad_call('mcp__ss_mcp', 'asin_list'),
    bad_call('sellersprite', ['asin_list']), {'call': None}, [], None])
def test_one_correction_can_continue_without_paid_retry(db, invalid):
    identifier = job(db)
    steps = iter([invalid, *discovery()])
    payloads = []
    def model(system, payload):
        assert '技能文档不是工具授权清单' in system
        payloads.append(payload)
        return next(steps)
    process_joint(db, identifier, clients={'sellersprite': Seller, 'xiyou': Xiyou}, model=model)
    status, result, error = read(db, identifier)
    assert status == 'partial' and result['phase'] == 'sample', error
    assert len(Seller.calls) == 1 and not Xiyou.calls
    assert len(result['calls']) == 1 and result['usage']['sellersprite'] == 1
    assert result['tool_selection_diagnostics'][0]['status'] == 'corrected'
    assert payloads[1]['tool_selection_error']
    assert 'never-log-this-value' not in json.dumps(result)


def test_repeated_invalid_selection_stops_with_specific_tool_and_keeps_evidence(db):
    identifier = job(db)
    execute(db, identifier, [discovery()[0], bad_call(), bad_call('xiyou', 'get_asin_bsr_trends')])
    status, result, error = read(db, identifier)
    assert status == 'partial' and 'xiyou/get_asin_bsr_trends' in error
    assert len(Seller.calls) == 1 and not Xiyou.calls
    assert result['calls'][0]['status'] == 'succeeded'
    assert result['usage'] == {'sellersprite': 1, 'xiyou': 0}
    assert len(result['tool_selection_diagnostics']) == 2


def test_repair_does_not_bypass_confirmed_asin_scope(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(phase='enrichment', selected_asins=[ASIN])
        row.result = json.dumps(result)
        session.commit()
    execute(db, identifier, [bad_call(), {'call': {'provider': 'xiyou', 'tool': 'get_asin_traffic',
        'arguments': {'country': 'US', 'asins': [OTHER]}}}])
    _, result, error = read(db, identifier)
    assert '超出了用户确认' in error
    assert not Xiyou.calls and len(Seller.calls) == 1
    assert result['scope_rejection']['asins'] == [OTHER]


def test_phase_menu_excludes_unconfirmed_review_and_quota_queries():
    live = {'sellersprite': {n: {'name': n} for n in ('asin_list', 'asin_review_list')},
            'xiyou': {n: {'name': n} for n in ('get_asin_info', 'get_asin_traffic', 'get_account_credit_quota')}}
    discovery_menu = collection_catalogs(live, 'discovery')
    assert set(discovery_menu['sellersprite']) == {'asin_list'}
    assert set(discovery_menu['xiyou']) == {'get_asin_info'}
    assert selection_issue(bad_call('sellersprite', 'asin_review_list'), discovery_menu)['reason'] == 'unavailable_tool'
    enrichment = collection_catalogs(live, 'enrichment')
    assert 'asin_review_list' in enrichment['sellersprite']
    assert 'get_account_credit_quota' not in enrichment['xiyou']
    assert 'get_account_credit_quota' in live['xiyou'] # never mutate source definitions


def test_diagnostic_survives_text_model_error_during_correction(db):
    identifier = job(db)
    execute(db, identifier, [bad_call(), RuntimeError('model unavailable')])
    _, result, _ = read(db, identifier)
    assert result['tool_selection_diagnostics'][0]['tool'] == 'keyword_aba_trend'
    assert not result['calls'] and not Seller.calls and not Xiyou.calls


@pytest.mark.parametrize('invalid,reason', [
    ({'complete': 'true'}, 'invalid_complete'),
    ({'complete': True, 'call': {}}, 'conflicting_actions'),
    ({'complete': True, 'candidates': {}}, 'invalid_completion_fields'),
    ({'complete': True, 'unavailable': []}, 'invalid_completion_fields'),
    ({'complete': True, 'notes': []}, 'invalid_completion_fields'),
    ({'call': {'provider': 'sellersprite', 'tool': 'asin_list', 'arguments': None}}, 'invalid_arguments'),
    ({'call': {'provider': 'sellersprite', 'tool': 'asin_list', 'arguments': []}}, 'invalid_arguments'),
    ({'call': {'provider': 'sellersprite', 'tool': 'asin_list', 'arguments': {}}}, 'invalid_arguments'),
])
def test_invalid_action_shapes_are_corrected_before_source_query(db, invalid, reason):
    assert selection_issue(invalid, {'sellersprite': Seller().catalog()})['reason'] == reason
    identifier = job(db)
    execute(db, identifier, [invalid, *discovery()])
    status, result, error = read(db, identifier)
    assert status == 'partial' and result['phase'] == 'sample', error
    assert result['tool_selection_diagnostics'][0]['reason'] == reason
    assert len(Seller.calls) == 1


def test_incomplete_json_gets_only_one_correction_before_source_query(db):
    identifier = job(db)
    execute(db, identifier, [json.JSONDecodeError('bad', '{', 1), *discovery()])
    status, result, error = read(db, identifier)
    assert status == 'partial' and result['phase'] == 'sample', error
    assert result['tool_selection_diagnostics'][0]['reason'] == 'invalid_json'
    assert len(Seller.calls) == 1


def test_repeated_missing_action_reports_real_reason_and_keeps_successful_calls(db):
    identifier = job(db)
    execute(db, identifier, [discovery()[0], {'sections': [], 'secret': 'never-log'}, {'tool_calls': []}])
    _, result, error = read(db, identifier)
    assert '缺少call查询动作' in error and '阶段性报告' in error
    assert len(Seller.calls) == 1 and len(result['calls']) == 1
    assert result['tool_selection_diagnostics'][-1]['response_shape']['known_fields'] == {'tool_calls': 'list'}
    assert 'never-log' not in json.dumps(result)


def test_enrichment_always_receives_standalone_action_contract(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(phase='enrichment', selected_asins=[ASIN])
        row.result = json.dumps(result)
        session.commit()
    payloads = []
    def model(system, payload):
        payloads.append(payload)
        assert ENRICH_CONTRACT in system
        assert '"complete":false,"call"' in payload['output_contract']
        assert '"complete":true' in payload['output_contract']
        assert 'call格式同发现阶段' not in payload['output_contract']
        return {'complete': True, 'notes': '本轮仅覆盖部分样本', 'unavailable': {}}
    process_joint(db, identifier, clients={'sellersprite': Seller, 'xiyou': Xiyou}, model=model)
    assert read(db, identifier)[1]['phase'] == 'report'
    assert len(payloads) == 2 and len(Seller.calls) == 1


def test_xiyou_schema_validation_includes_backend_provided_intent():
    catalogs = {'xiyou': {'get_asin_traffic': {'inputSchema': {'type': 'object',
        'required': ['country', 'user_task', 'intent_summary']}}}}
    choice = {'call': {'provider': 'xiyou', 'tool': 'get_asin_traffic', 'arguments': {'country': 'US'}}}
    assert selection_issue(choice, catalogs) is None
    assert choice['call']['arguments'] == {'country': 'US'}


def test_shape_diagnostic_does_not_copy_arbitrary_fields_or_content():
    assert selection_shape({'secret-value': 'never-log', 'call': {'arguments': {'token': 'never-log'}}}) == {
        'root_type': 'dict', 'known_fields': {'call': 'dict'}, 'call_fields': {'arguments': 'dict'}}
