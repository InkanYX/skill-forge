import copy

from app.joint_collection_policy import batch_arguments, product_gaps, refine_model_call
from app.joint_gap_retry import next_retry, prepare
from app.joint_research_report import make_report
from app.joint_enrichment_plan import next_call
from app.joint_report_data import evidence_index
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN, PARENT, db, job, read, Seller, Xiyou, partial_completion


def history_catalog():
    return {'sellersprite': {'asin_sales_trend': {'inputSchema': {'type': 'object',
        'properties': {'marketplace': {}, 'asin': {}, 'metrics': {'type': 'array',
            'items': {'enum': ['parentSales', 'parentSalesAmount', 'childSales']}},
            'monthRange': {'type': 'object', 'properties': {'startDate': {}, 'endDate': {}}}}}}}}


def partial_history():
    result = fixture()
    entry = result['calls'][1]
    entry['arguments'].update(metrics=['parentSales', 'parentSalesAmount', 'childSales'],
        monthRange={'startDate': '2025-12', 'endDate': '2026-01'})
    entry['response']['billing'] = {'chargedUnits': 1}
    return result


def test_only_missing_revenue_month_is_requested_without_touching_original():
    result = partial_history()
    before = copy.deepcopy(result['calls'])
    prepare(result)
    retry = next_retry(CONFIG, result, history_catalog())
    assert retry['arguments']['metrics'] == ['parentSalesAmount']
    assert retry['arguments']['monthRange'] == {'startDate': '2025-12', 'endDate': '2025-12'}
    assert retry['gap_retry_plan']['source_call'] == 'C002'
    assert result['calls'] == before


def test_revenue_supplement_is_visible_and_original_retry_limit_survives_new_arguments():
    result = partial_history()
    prepare(result)
    retry = next_retry(CONFIG, result, history_catalog())
    retry.update(id='C005', gap_retry_of='C002', response={'series': {
        'parentSalesAmount': [{'date': '2025-12', 'value': 1234}]}, 'billing': {'chargedUnits': 1}})
    result['calls'].append(retry)
    report = make_report({**CONFIG, 'end_month': '2026-01'}, result, draft())
    assert report['template_metrics'][1]['value'] == 1234
    assert 'C005#/series/parentSalesAmount/0/value' in report['template_metrics'][1]['refs']
    assert 'C002#/series/parentSales/0/value' in report['template_metrics'][0]['refs']
    prepare(result)
    assert result['gap_retry_candidates'] == []
    result['calls'][-1]['status'] = 'unknown'
    prepare(result)
    assert result['gap_retry_candidates'] == []  # uncertain supplement cannot trigger another order


def test_unsupported_field_selection_does_not_replay_full_history():
    result = partial_history()
    prepare(result)
    catalogs = history_catalog()
    catalogs['sellersprite']['asin_sales_trend']['inputSchema']['properties'].pop('metrics')
    assert next_retry(CONFIG, result, catalogs) is None


def test_missing_child_history_alone_does_not_recharge_family_history():
    result = partial_history()
    result['calls'][1]['response']['series']['parentSalesAmount'].append({'date': '2025-12', 'value': 0})
    prepare(result)
    assert not result['gap_retry_candidates']


def complete_info(result):
    result['calls'][0]['response'].update(dataMode='NEAR_30_DAYS')
    result['calls'][0]['response']['items'][0].update(title='Metal carport', price=200,
        rating=4.5, reviewCount=0, monthlySales=0, monthlySalesScope='family')


def test_qualified_first_source_skips_second_but_variant_and_wrong_site_do_not():
    result = fixture()
    complete_info(result)
    assert not product_gaps(CONFIG, result, [ASIN])[ASIN]
    args, _, reason = refine_model_call(CONFIG, result, 'xiyou', 'get_asin_info',
        {'country': 'US', 'asins': [ASIN]}, {'properties': {'asins': {'maxItems': 100}}})
    assert args['asins'] == [] and reason
    result['calls'][0]['response']['items'][0]['monthlySalesScope'] = 'representative_variant'
    assert product_gaps(CONFIG, result, [ASIN])[ASIN] == ['parent_recent_sales']
    result['calls'][0]['arguments']['marketplace'] = 'DE'
    assert 'parent' in product_gaps(CONFIG, result, [ASIN])[ASIN]


def test_real_refresh_does_not_reuse_old_rolling_window_snapshot():
    result = fixture()
    complete_info(result)
    result['collection_round'] = 1
    assert 'parent_recent_sales' in product_gaps(CONFIG, result, [ASIN])[ASIN]


def test_partial_product_query_cannot_be_recharged_as_a_smaller_batch():
    result = fixture()
    result['calls'].append({'id': 'X005', 'provider': 'xiyou', 'tool': 'get_asin_info',
        'arguments': {'country': 'US', 'asins': [ASIN, PARENT]}, 'status': 'succeeded', 'response': {}})
    args, _, reason = refine_model_call(CONFIG, result, 'xiyou', 'get_asin_info',
        {'country': 'US', 'asins': [ASIN]}, {'properties': {'asins': {}}})
    assert reason and not args['asins']


def test_known_parent_change_is_not_retried_to_fill_a_report_total():
    result = partial_history()
    result['calls'][1]['response']['parentChangeHis'] = [{'date': '2026-01', 'parentAsin': 'B000000009'}]
    prepare(result)
    assert next_retry(CONFIG, result, history_catalog()) is None


def billed(size, cost, *, site='US', provider='xiyou', extra=None):
    return {'provider': provider, 'tool': 'get_asin_info', 'status': 'succeeded',
        'arguments': {'country': site, 'asins': [f'B{i:09}' for i in range(size)], **(extra or {})},
        'response': {}, 'billing': {'cost_credits': cost}}


def batch(calls, total=4, maximum=100):
    return batch_arguments('xiyou', 'get_asin_info',
        {'country': 'US', 'asins': [f'B{i:09}' for i in range(total)]},
        {'properties': {'asins': {'type': 'array', 'maxItems': maximum}}}, {'calls': calls})


def test_flat_or_linear_cost_not_confused_with_request_count_savings():
    args, policy = batch([billed(1, 3), billed(4, 3)])
    assert len(args['asins']) == 4 and policy['basis'] == 'no_lower_observed_charge'
    args, policy = batch([billed(1, 3), billed(4, 12)])
    assert len(args['asins']) == 4 and policy['basis'] == 'no_lower_observed_charge'


def test_more_requests_only_chosen_when_actual_comparable_cost_is_lower():
    args, policy = batch([billed(2, 2), billed(4, 9)])
    assert len(args['asins']) == 2 and policy['basis'] == 'lower_observed_charge'
    assert policy['pending'] == 2


def test_unknown_other_site_or_different_parameters_cannot_supply_price_guesses():
    for observations in ([], [billed(4, 9)], [billed(2, 2, site='DE'), billed(4, 9)],
            [billed(2, 2, extra={'mode': 'other'}), billed(4, 9)],
            [billed(2, 2), billed(2, 7), billed(4, 9)]):
        args, policy = batch(observations)
        assert len(args['asins']) == 4 and policy['basis'] == 'schema_limit_cost_unknown'
    args, policy = batch([], total=7, maximum=3)
    assert len(args['asins']) == 3 and policy['pending'] == 4


def test_model_cannot_bypass_once_per_history_guard_by_changing_metrics():
    result = partial_history()
    _, _, reason = refine_model_call(CONFIG, result, 'sellersprite', 'asin_sales_trend',
        {'marketplace': 'US', 'asin': ASIN, 'metrics': ['parentSalesAmount']}, {})
    assert reason


def test_batch_with_minimum_size_does_not_leave_unqueryable_remainder():
    args, _ = batch_arguments('xiyou', 'get_asin_info', {'country': 'US', 'asins': [f'B{i:09}' for i in range(4)]},
        {'properties': {'asins': {'maxItems': 3, 'minItems': 2}}}, {'calls': []})
    assert len(args['asins']) == 2


def test_live_batch_limit_leaves_remaining_targets_for_following_action():
    result = fixture()
    result['selected_asins'] += ['B000000008', 'B000000009']
    catalogs = {'sellersprite': {}, 'xiyou': {'get_asin_info': {'inputSchema': {'type': 'object',
        'properties': {'country': {}, 'asins': {'type': 'array', 'maxItems': 2},
            'user_task': {}, 'intent_summary': {}}, 'additionalProperties': False}}}}
    choice = next_call(CONFIG, result, catalogs, evidence_index(CONFIG, result))
    assert choice['call']['arguments']['asins'] == [ASIN, 'B000000008']
    assert choice['batch_policy']['pending'] == 1
    result['calls'].append({'id': 'X005', **choice['call'], 'status': 'succeeded', 'response': {}})
    choice = next_call(CONFIG, result, catalogs, evidence_index(CONFIG, result))
    assert choice['call']['arguments']['asins'] == ['B000000009']


def test_execution_preserves_narrowed_arguments_and_supplement_provenance(db):
    import json
    from sqlalchemy.orm import Session
    from app.market_insights import MarketQuery
    from app.joint_research import process_joint
    from app.joint_gap_retry import call_key
    identifier = job(db, {**CONFIG, 'end_month': '2026-01'})
    result = partial_history()
    result['phase'] = 'enrichment'
    for item in result['calls']: item['key'] = call_key(item)
    prepare(result)
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        row.result = json.dumps(result)
        session.commit()
    class HistorySeller(Seller):
        executed = []
        def catalog(self): return history_catalog()['sellersprite']
        def call(self, tool, args):
            self.executed.append(copy.deepcopy(args))
            return {'series': {'parentSalesAmount': [{'date': '2025-12', 'value': 1234}]},
                    'billing': {'chargedUnits': 1}}
    process_joint(db, identifier, clients={'sellersprite': HistorySeller, 'xiyou': Xiyou},
        model=lambda *args: partial_completion())
    _, saved, error = read(db, identifier)
    assert not error
    assert len(HistorySeller.executed) == 1
    entry = saved['calls'][-1]
    assert entry['arguments']['metrics'] == ['parentSalesAmount']
    assert entry['gap_retry_of'] == entry['gap_retry_plan']['source_call'] == 'C002'
    assert make_report({**CONFIG, 'end_month': '2026-01'}, saved, draft())['template_metrics'][1]['value'] == 1234
