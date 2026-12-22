import copy

from app.joint_gap_retry import prepare, call_key
from app.joint_research_report import make_report
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, PARENT


def test_partial_history_gets_one_retry_including_missing_revenue_and_real_zero():
    result = fixture()
    call = result['calls'][1]
    call['arguments'].update(metrics=['parentSales', 'parentSalesAmount'],
        monthRange={'startDate': '2025-12', 'endDate': '2026-01'})
    call['response']['billing'] = {'chargedUnits': 1}
    prepare(result)
    assert result['gap_retry_candidates'] == ['C002']  # sales complete, revenue incomplete
    retry = copy.deepcopy(call)
    retry.update(id='C005', gap_retry_of='C002')
    result['calls'].append(retry)
    prepare(result)
    assert result['gap_retry_candidates'] == []
    result['calls'].pop()
    call['response']['series']['parentSalesAmount'].append({'date': '2025-12', 'value': 0})
    prepare(result)
    assert result['gap_retry_candidates'] == []  # every month covered, zero is valid


def test_shorter_retry_keeps_old_history_new_overlap_wins_without_double_count():
    result = fixture()
    call = result['calls'][1]
    call['key'] = call_key(call)
    retry = copy.deepcopy(call)
    retry.update(id='C005', gap_retry_of='C002')
    retry['response']['series'] = {'parentSales': [{'date': '2026-01', 'value': 10}],
                                  'parentSalesAmount': [{'date': '2026-01', 'value': 50}]}
    result['calls'].append(retry)
    report = make_report({**CONFIG, 'end_month': '2026-01'}, result, draft())
    assert [m['value'] for m in report['template_metrics'][:2]] == [110, 50]
    assert report['template_metrics'][0]['coverage'] == {'covered': 2, 'expected': 2, 'complete': True}
    assert report['template_metrics'][1]['coverage']['covered'] == 1
    assert 'C002#/series/parentSales/0/value' in report['template_metrics'][0]['refs']
    assert 'C005#/series/parentSales/0/value' in report['template_metrics'][0]['refs']


def test_parent_change_history_is_preserved_and_explained_without_fabricated_total():
    result = fixture()
    result['calls'][1]['response']['parentChangeHis'] = [{'date': '2026-01-01', 'parentAsin': 'B099999998'}]
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][0]['value'] is None
    gap = report['family_history_gaps'][0]
    assert gap['parent'] == PARENT and gap['source_months'] == ['2025-12', '2026-01']
    assert not gap['usable_months']
    assert '父体变更' in gap['reason']
    assert '查看家族历史缺口' in report['html']
    history = next(t for t in report['template_tables'] if t['slot'] == 'parent_history')
    assert history['rows'][0]['parent_sales']['value'] == 100


def test_no_monthly_family_data_cannot_use_variant_snapshot_as_total():
    result = fixture()
    result['calls'].pop(1)
    result['calls'][0]['response']['items'][0].update(monthlySales=999, monthlySalesScope='representative_variant')
    report = make_report(CONFIG, result, draft())
    assert all(m['value'] is None for m in report['template_metrics'][:2])
    assert not report['template_metrics'][0]['coverage']['complete']


def test_family_sales_amount_with_explicit_other_currency_is_not_dollars():
    result = fixture()
    result['calls'][1]['response']['currency'] = 'EUR'
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][0]['value'] == 100
    assert report['template_metrics'][1]['value'] is None
