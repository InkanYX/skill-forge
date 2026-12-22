"""Family history stays complete across collection days without inflating totals."""
import copy

from app.joint_enrichment_plan import next_call
from app.joint_market_data import evidence
from app.joint_report_data import evidence_index
from app.joint_research_report import make_report
from test_joint_balanced_collection import catalog
from test_joint_market_totals import market_fixture
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN, PARENT


def monthly(report):
    return next(t for t in report['template_tables'] if t['slot'] == 'monthly_sales')


def second_family(result, *, parent='B000000009', asin='B000000008'):
    result['selected_asins'].append(asin)
    result['calls'][0]['response']['items'].append({'asin': asin, 'parentAsin': parent})
    entry = copy.deepcopy(result['calls'][1])
    entry.update(id='F002', created_at='2026-12-18T09:00:00Z')
    entry['arguments']['asin'] = asin
    entry['response']['series']['parentSales'][0]['value'] = 200
    result['calls'].append(entry)
    return entry


def test_different_capture_days_sum_all_selected_families_and_keep_zero():
    result = fixture()
    second_family(result)
    report = make_report({**CONFIG, 'end_month': '2026-01'}, result, draft())
    rows = monthly(report)['rows']
    assert [r['sales']['value'] for r in rows] == [300, 0]
    assert [r['coverage']['value'] for r in rows] == ['2/2', '2/2']
    assert all(p['complete'] for p in report['family_monthly_coverage'])
    assert set(rows[0]['sales']['refs']) == {'C002#/series/parentSales/0/value', 'F002#/series/parentSales/0/value'}
    assert '家族覆盖：2/2' in report['html']


def test_same_family_siblings_and_refreshed_query_count_once():
    result = fixture()
    entry = second_family(result, parent=PARENT)
    report = make_report({**CONFIG, 'end_month': '2026-01'}, result, draft())
    assert monthly(report)['rows'][0]['sales']['value'] == 200
    assert monthly(report)['rows'][0]['coverage']['value'] == '1/1'
    newer = copy.deepcopy(entry)
    newer['id'] = 'F003'
    newer['response']['series']['parentSales'][0]['value'] = 250
    result['calls'].append(newer)
    assert monthly(make_report(CONFIG, result, draft()))['rows'][0]['sales']['value'] == 250


def test_partial_coverage_is_disclosed_and_unselected_or_wrong_site_is_excluded():
    result = fixture()
    second = second_family(result)
    second['arguments']['marketplace'] = 'DE'
    report = make_report({**CONFIG, 'end_month': '2026-01'}, result, draft())
    assert monthly(report)['rows'][0]['sales']['value'] == 100
    assert monthly(report)['rows'][0]['coverage']['value'] == '1/2'
    assert not report['family_monthly_coverage'][0]['complete']
    result['selected_asins'].pop()
    second['arguments']['marketplace'] = 'US'
    assert monthly(make_report(CONFIG, result, draft()))['rows'][0]['sales']['value'] == 100


def test_sales_and_revenue_not_spliced_across_responses():
    result = fixture()
    older = result['calls'][1]
    older['response']['series']['parentSalesAmount'] = [{'date': '2025-12', 'value': 1234}]
    updated = copy.deepcopy(older)
    updated['id'] = 'F002'
    updated['response']['series'].pop('parentSalesAmount')
    updated['response']['series']['parentSales'][0]['value'] = 200
    result['calls'].append(updated)
    row = monthly(make_report(CONFIG, result, draft()))['rows'][0]
    assert row['sales']['value'] == 200 and row['revenue']['value'] is None


def test_near_30_days_dates_visible_and_wrong_duration_rejected():
    config, result = market_fixture()
    root = result['calls'][5]['response']['data']
    root.update(periodStart='2026-11-19', periodEnd='2026-12-18')
    report = make_report(config, result, draft())
    assert report['market_evidence']['recent']['period'] == '近30天 · 2026-11-19—2026-12-18'
    assert report['template_metrics'][0]['period'] == '2025-12—2026-01'
    assert 'data-metric-period>2025-12—2026-01' in report['html']
    root['periodStart'] = '2026-11-01'
    assert evidence(config, result)['recent'] is None


def test_only_one_selected_sibling_fallback_after_empty_family_history():
    result = fixture()
    sibling = 'B000000008'
    result['selected_asins'].append(sibling)
    result['calls'][0]['response']['items'].append({'asin': sibling, 'parentAsin': PARENT})
    result['calls'][1]['response']['series'] = {}
    tools = catalog()
    tools['sellersprite'] = {k: v for k, v in tools['sellersprite'].items() if k == 'asin_sales_trend'}
    choice = next_call(CONFIG, result, tools, evidence_index(CONFIG, result))
    assert choice['call']['arguments']['asin'] == sibling
    result['calls'].append({'id': 'F002', **choice['call'], 'status': 'succeeded', 'response': {}})
    assert next_call(CONFIG, result, tools, evidence_index(CONFIG, result)) is None
    result['calls'].pop()
    result['calls'][1]['status'] = 'unknown'
    assert next_call(CONFIG, result, tools, evidence_index(CONFIG, result)) is None
