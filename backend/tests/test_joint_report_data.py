"""Real provider response shapes, partial coverage and original JSON pointers."""
import copy
import pytest
from app.joint_report_data import evidence_index, requirements, comparison_start
from app.joint_research import guard_call
from app.joint_research_report import make_report
from test_joint_research import CONFIG, ASIN, PARENT


def draft():
    return {'summary': 'test', 'verdict': '证据不足', 'sections': [{'title': '来源', 'body': '根据已保存的来源。', 'refs': ['C001#/items/0']}]}


def fixture():
    def call(i, tool, response, args=None, provider='sellersprite'):
        return dict(id=f'C{i:03}', tool=tool, provider=provider, status='succeeded',
                    arguments=args or {'marketplace': 'US'}, created_at='2026-12-17T09:00:00Z', response=response)
    calls = [call(1, 'asin_detail', {'items': [{'asin': ASIN, 'parentAsin': PARENT, 'brand': 'Test'}]}),
             call(2, 'asin_sales_trend', {'series': {'parentSales': [{'date': '2025-12', 'value': 100}, {'date': '2026-01', 'value': 0}],
                 'parentSalesAmount': [{'date': '2026-01', 'value': 0}]}, 'parentChangeHis': []}, {'marketplace': 'US', 'asin': ASIN}),
             call(3, 'keyword_trend', {'granularity': 'MONTH', 'series': {'searchVolume': [{'date': '2025-12', 'value': 1000}, {'date': '2026-01', 'value': 0}]}},
                  {'marketplace': 'US', 'keyword': 'bike tent'}),
             call(4, 'get_asin_traffic', {'data': {'entities': [{'asin': ASIN, 'organicTrafficRatio': .8, 'advertisingTrafficRatio': .2, 'totalTrafficGrowthRate': -.1}]}}, {'country': 'US'}, 'xiyou')]
    return dict(calls=calls, selected_asins=[ASIN], usage={'sellersprite': 3, 'xiyou': 1})


def test_partial_series_success_is_not_complete_and_empty_business_envelope_is_not_data():
    result = fixture()
    coverage = {r['slot']: r for r in requirements(CONFIG, result)}
    assert coverage['identity']['complete']
    assert not coverage['monthly_sales']['complete']
    assert f'{PARENT}:2026-02' in coverage['monthly_sales']['missing']
    assert f'{PARENT}:2026-01' not in coverage['monthly_sales']['missing']
    result['calls'][1]['response'] = {'series': {'parentSales': []}, 'billing': {'chargedUnits': 1}}
    assert not evidence_index(CONFIG, result)['monthly']


def test_fixed_slots_read_saved_data_when_model_omits_tables_and_charts():
    config = {**CONFIG, 'end_month': '2026-01', 'keywords': []}
    report = make_report(config, fixture(), draft())
    monthly = next(t for t in report['template_tables'] if t['slot'] == 'monthly_sales')
    assert [r['sales']['value'] for r in monthly['rows']] == [100, 0]
    assert monthly['rows'][0]['revenue']['value'] is None
    assert monthly['rows'][1]['revenue']['value'] == 0
    assert monthly['rows'][0]['sales']['refs'] == ['C002#/series/parentSales/0/value']
    traffic = next(t for t in report['template_tables'] if t['slot'] == 'traffic')
    assert traffic['rows'][0]['change']['value'] == -10
    assert all(v['index'] is not None for v in report['template_overview'][:2])
    assert report['template_metrics'][0]['value'] == 100


def test_representative_variant_cannot_become_family_sales_or_monthly_become_rolling_30():
    result = fixture()
    result['calls'][0]['tool'] = 'asin_list'
    response = result['calls'][0]['response']
    response['dataMode'] = 'NEAR_30_DAYS'
    row = response['items'][0]
    row.update(monthlySales=100, monthlyRevenue=5000, monthlySalesScope='representative_variant', currency='USD')
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][0]['value'] == 100
    row['monthlySalesScope'] = 'family'
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][0]['value'] == 100  # only monthly history counts
    assert report['representative_family_metrics'][0]['value'] == 100
    assert report['representative_family_metrics'][1]['value'] == 5000
    response['dataMode'] = 'MONTHLY'
    assert make_report(CONFIG, result, draft())['template_metrics'][0]['value'] == 100


def test_parent_changes_siblings_and_duplicate_family_queries_do_not_inflate_panel():
    result = fixture()
    child_call = copy.deepcopy(result['calls'][1])
    child_call['id'] = 'C005'
    child_call['arguments']['asin'] = PARENT
    result['calls'].append(child_call)
    assert len(evidence_index(CONFIG, result)['monthly']) == 3
    result['calls'][1]['response']['parentChangeHis'] = [{'date': '2026-01-01', 'parentAsin': 'B099999998'}]
    result['calls'] = result['calls'][:-1]
    assert not evidence_index(CONFIG, result)['monthly']
    result['calls'][1]['arguments']['asin'] = 'B099999998'
    assert not evidence_index(CONFIG, result)['monthly']


def test_daily_keyword_data_and_competitor_monthly_tool_are_not_search_history():
    result = fixture()
    result['calls'][2]['response']['granularity'] = 'DAY'
    assert not evidence_index(CONFIG, result)['keywords']
    result['calls'][2]['tool'] = 'get_keyword_analysis_monthly'
    assert not evidence_index(CONFIG, result)['keywords']


def test_comparison_window_allowed_only_for_search_history_and_monthrange_checked():
    result = fixture()
    args = {'marketplace': 'US', 'keyword': 'bike tent', 'dateRange': {'startDate': '2024-12-01', 'endDate': '2025-11-30'}}
    assert comparison_start(CONFIG) == '2024-12'
    guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'keyword_trend', args, {})
    with pytest.raises(ValueError, match='时间窗口'):
        guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_sales_trend', {'marketplace': 'US', 'asin': ASIN, 'monthRange': {'startDate': '2024-12'}}, {})
    args['dateRange']['startDate'] = '2024-11-01'
    with pytest.raises(ValueError, match='时间窗口'):
        guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'keyword_trend', args, {})


def test_review_success_without_in_period_positive_and_negative_is_incomplete():
    result = fixture()
    result['calls'].append(dict(id='C005', tool='asin_review_list', provider='sellersprite', status='succeeded',
        arguments={'asin': PARENT}, response={'reviews': [{'date': '2026-12-17', 'star': 1, 'content': 'bad'}, {'date': '2026-05-01', 'star': 5, 'content': 'good'}]}))
    coverage = next(r for r in requirements(CONFIG, result) if r['slot'] == 'reviews')
    assert coverage['missing'] == ['研究期差评']
    assert coverage['valid_count'] == 1


def test_annual_growth_requires_all_months_of_both_periods():
    from app.joint_report_data import months
    result = fixture()
    response = result['calls'][2]['response']
    response['series']['searchVolume'] = [{'date': m, 'value': 2000 if m < CONFIG['start_month'] else 1000}
        for m in months('2024-12', '2026-11')]
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][2]['value'] == -50
    response['series']['searchVolume'][0]['value'] = None
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][2]['value'] is None
    demand = next(t for t in report['template_tables'] if t['slot'] == 'keyword_demand')
    assert demand['rows'][0]['current']['value'] == 12000
    assert demand['rows'][0]['previous']['value'] is None


def test_malformed_series_is_missing_instead_of_crashing_report():
    result = fixture()
    result['calls'][1]['response']['series'] = []
    result['calls'][2]['response']['series'] = {'searchVolume': 'not a series'}
    report = make_report(CONFIG, result, draft())
    assert next(t for t in report['template_tables'] if t['slot'] == 'monthly_sales')['missing']
    assert next(t for t in report['template_tables'] if t['slot'] == 'keyword_demand')['missing']
