"""Actual v2 payload shapes; no provider calls or model requests."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

from app.joint_enrichment_plan import next_call
from app.joint_keyword_depth import proposals as keyword_proposals, series_data, history_proposals
from app.joint_market_dimensions import DISTRIBUTIONS, proposals, source_rows
from app.joint_report_data import evidence_index, requirements
from app.joint_research import evidence_ref, guard_call
from app.joint_research_report import make_report
from app.joint_sampling import async_review_poll_allowed, family_fallback, review_actions
from test_joint_market_totals import market_fixture
from test_joint_report_data import draft, fixture
from test_joint_research import CONFIG, ASIN, PARENT


def append(result, tool, raw, args, *, status='succeeded'):
    entry = {'id': f'C{len(result["calls"])+1:03}', 'provider': 'sellersprite', 'tool': tool,
        'status': status, 'response': raw, 'arguments': args, 'created_at': '2026-12-18T02:00:00Z'}
    result['calls'].append(entry)
    return entry


def dimensions_fixture():
    config, result = market_fixture()
    initial = proposals(config, result)
    category = initial[0][2]['categoryId']
    append(result, 'category_trend', {'dataMonth': '202611', 'periodStart': '2026-11-01', 'periodEnd': '2026-11-30',
        'metrics': [{'metric': metric, 'buckets': [{'key': 'a', 'label': '分组A', 'products': 30,
            'productShare': .3, 'sales': 200, 'salesShare': .4}, {'key': 'b', 'label': '分组B', 'products': 70,
            'productShare': .7, 'sales': 300, 'salesShare': .6}]} for metric in DISTRIBUTIONS]}, initial[0][2])
    for dimension in ('product', 'brand', 'seller'):
        field = {'product': 'asin', 'brand': 'brand', 'seller': 'sellerName'}[dimension]
        append(result, 'category_top_list', {'dataMonth': '202611', 'dimension': dimension,
            'items': [{field: 'Test', 'sales': 100, 'salesShare': .25, 'newProducts': 2, 'newSalesRatio': .1}]},
            {'marketplace': 'US', 'categoryId': category, 'dimension': dimension})
    return config, result


def table(report, slot):
    return next(t for t in report['template_tables'] if t['slot'] == slot)


def test_structure_fetches_only_remaining_category_dimensions_and_concentrations():
    config, result = market_fixture()
    actions = proposals(config, result)
    assert len(actions) == 3
    assert set(actions[0][2]['metrics']) == set(DISTRIBUTIONS) - {'price', 'ratingValue'}
    assert all('dataMonth' not in a[2] for a in actions)
    assert [a[2]['dimension'] for a in actions[1:]] == ['product', 'seller']
    for _, tool, args in actions:
        append(result, tool, {}, args)
    assert proposals(config, result) == []  # empty is not a retry signal


@pytest.mark.parametrize('status', ['failed', 'pending', 'unknown'])
def test_structure_never_replays_failed_or_uncertain_queries(status):
    config, result = market_fixture()
    for _, tool, args in proposals(config, result):
        append(result, tool, {}, args, status=status)
    assert not proposals(config, result)


def test_structural_evidence_binds_chart_and_exact_references_without_renormalizing():
    config, result = dimensions_fixture()
    report = make_report(config, result, draft())
    assert len(table(report, 'market_structure')['rows']) == 12
    assert len([r for r in table(report, 'market_concentration')['rows'] if r['dimension']['value'] != '所选样本品牌']) == 2
    first = table(report, 'market_structure')['rows'][0]
    assert first['productShare']['value'] == 30
    assert evidence_ref(result['calls'], first['productShare']['refs'][0]) == .3
    assert table(report, 'market_concentration')['rows'][0]['salesShare']['value'] == 25
    assert table(report, 'market_concentration')['rows'][0]['newSalesRatio']['value'] == 10
    assert 'data-visual-slot="structure_price"' not in report['html']  # category price cannot fill selected price
    assert 'data-detail-slot="market_structure"' in report['html']
    assert not proposals(config, result)
    assert not next(r for r in requirements(config, result) if r['slot'] == 'market_structure')['complete']


def test_wrong_site_category_and_invalid_percentage_are_not_accepted():
    config, result = dimensions_fixture()
    call = next(c for c in result['calls'] if c['tool'] == 'category_trend')
    call['arguments']['marketplace'] = 'DE'
    assert not source_rows(config, result)[0]
    call['arguments']['marketplace'] = 'US'
    call['response']['categoryId'] = 'unrelated'
    assert not source_rows(config, result)[0]
    call['response'].pop('categoryId')
    call['response']['metrics'][2]['buckets'][0]['productShare'] = 30
    assert table(make_report(config, result, draft()), 'market_structure')['rows'][0]['productShare']['value'] is None


def test_no_verified_category_no_structural_queries_and_honest_empty_report():
    result = fixture()
    assert not proposals(CONFIG, result)
    report = make_report(CONFIG, result, draft())
    assert table(report, 'market_structure')['missing']
    assert not next(r for r in report['data_requirements'] if r['slot'] == 'market_structure')['complete']


def test_entry_assessment_uses_six_month_cutoff_and_unknown_is_not_old():
    result = fixture()
    products = result['calls'][0]['response']['items']
    products[0].update(availableDate='2026-08-01', ratings=20)
    other, unknown, future = 'B000000008', 'B000000007', 'B000000006'
    result['selected_asins'] += [other, unknown, future]
    products += [{'asin': other, 'availableDate': '2024-01-01', 'ratings': 100},
                 {'asin': unknown, 'ratings': 50}, {'asin': future, 'availableDate': '2026-12-01', 'ratings': 1}]
    report = make_report(CONFIG, result, draft())
    rows = table(report, 'entry_barriers')['rows']
    assert [r['count']['value'] for r in rows] == [1, 1]
    assert [r['share']['value'] for r in rows] == [50, 50]
    assert [r['review_median']['value'] for r in rows] == [20, 100]
    details = {r['asin']['value']: r for r in table(report, 'entry_profiles')['rows']}
    assert details[unknown]['cohort']['value'] == '日期未取得'
    assert details[future]['cohort']['value'] == '研究期后上架'


def test_sparse_family_months_allow_only_one_known_parent_fallback():
    result = fixture()
    index = evidence_index(CONFIG, result)
    assert family_fallback(CONFIG, result, index, PARENT, ASIN) == PARENT
    second = copy.deepcopy(result['calls'][1])
    second['arguments']['asin'] = PARENT
    second['id'] = 'H2'
    result['calls'].append(second)
    assert family_fallback(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN) is None
    result['calls'].pop()
    result['calls'][1]['status'] = 'unknown'
    assert family_fallback(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN) is None


def test_partial_parent_history_uses_selected_child_once():
    result = fixture()
    result['calls'][1]['arguments']['asin'] = PARENT
    assert family_fallback(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN) == ASIN


def test_keyword_history_fills_only_unrequested_intervals_and_never_retries_nulls():
    result = fixture()
    first = result['calls'][2]
    first['arguments']['dateRange'] = {'startDate': '2025-12-01', 'endDate': '2026-11-30'}
    actions = history_proposals(CONFIG, result, evidence_index(CONFIG, result))
    prior = next(a for a in actions if a[2]['keyword'] == 'bike tent')
    assert prior[2]['dateRange'] == {'startDate': '2024-12-01', 'endDate': '2025-11-30'}
    assert set(prior[2]['metrics']) == {'searchVolume', 'purchaseVolume', 'purchaseRate'}
    append(result, prior[1], {'series': {'searchVolume': []}}, prior[2])
    assert not any(a[2]['keyword'] == 'bike tent' for a in history_proposals(CONFIG, result, evidence_index(CONFIG, result)))


def reviews(result, *, dates=None, all_done=True, total=300):
    dates = dates or ['2026-12-01']*100
    return append(result, 'asin_review_list', {'reviews': [
        {'content': f'Review {i}', 'date': d, 'star': 5, 'reviewId': str(i)} for i, d in enumerate(dates)],
        'allStarsDone': all_done, 'totalReviewCount': total},
        {'marketplace': 'US', 'asin': ASIN, 'page': 1, 'size': 100, 'sortField': 'DATE', 'sortOrder': 'DESC'})


def test_review_page_after_newer_out_of_period_page_then_stops_at_old_date():
    result = fixture()
    first = reviews(result)
    actions = review_actions(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN)
    assert actions[0][2]['page'] == 2
    second = copy.deepcopy(first)
    second.update(id='R2', arguments=actions[0][2])
    second['response']['reviews'] = [{'content': 'Old', 'date': '2024-01-01', 'star': 3}]*100
    result['calls'].append(second)
    assert not review_actions(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN)


def test_review_one_polarity_sample_without_exhausting_all_reviews():
    result = fixture()
    reviews(result, dates=['2026-02-01']*100)
    actions = review_actions(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN)
    assert actions[0][2]['star'] == [1, 2, 3]
    append(result, 'asin_review_list', {'reviews': []}, actions[0][2])
    assert not review_actions(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN)


def test_async_review_poll_is_delayed_bounded_and_never_unknown_retry():
    result = fixture()
    first = reviews(result, all_done=False)
    first['created_at'] = datetime.now(timezone.utc).isoformat()
    assert not async_review_poll_allowed(result, first['arguments'])
    first['created_at'] = (datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()
    assert async_review_poll_allowed(result, first['arguments'])
    second = copy.deepcopy(first)
    second['id'] = 'R2'
    result['calls'].append(second)
    assert not async_review_poll_allowed(result, first['arguments'])
    assert not review_actions(CONFIG, result, evidence_index(CONFIG, result), PARENT, ASIN)
    result['calls'].pop()
    first['status'] = 'unknown'
    assert not async_review_poll_allowed(result, first['arguments'])


def test_review_async_status_is_missing_even_when_snapshot_has_reviews():
    result = fixture()
    reviews(result, dates=['2026-02-01']*100, all_done=False)
    report = make_report(CONFIG, result, draft())
    missing = next(r['missing'] for r in report['data_requirements'] if r['slot'] == 'reviews')
    assert any('异步采集' in m for m in missing)
    assert '异步采集中' in report['html']


def test_keyword_depth_reuses_fields_scales_ratios_and_keeps_aba_separate():
    result = fixture()
    append(result, 'keyword_related_list', {'items': [{'keyword': 'bike tent', 'purchaseRate': .02,
        'titleDensity': 4, 'spr': 7, 'searchVolume': 1200, 'month': '202611'}]},
        {'marketplace': 'US', 'seedKeyword': 'bike tent'})
    append(result, 'keyword_aba_trend', {'granularity': 'MONTH', 'series': {
        'abaRank': [{'date': '2026-11-01', 'value': 123}],
        'abaSearchVolume': [{'date': '2026-11-01', 'value': 9999}],
        'top3ClickShare': [{'date': '2026-11-01', 'value': .4}],
        'top3ConversionShare': [{'date': '2026-11-01', 'value': .5}]}},
        {'marketplace': 'US', 'keyword': 'bike tent'})
    report = make_report(CONFIG, result, draft())
    row = next(r for r in table(report, 'keyword_depth')['rows'] if r['keyword']['value'] == 'bike tent')
    assert row['purchase_rate']['value'] == 2
    assert row['click_share']['value'] == 40 and row['conversion_share']['value'] == 50
    assert row['title_density']['value'] == 4 and row['spr']['value'] == 7
    assert row['aba_rank']['value'] == 123 and row['coverage']['value'] == '2/12个月'
    assert '2026-11' not in evidence_index(CONFIG, result)['keywords']['bike tent']
    assert 'data-visual-slot="depth_abaRank"' in report['html']
    assert '关键词深度分析' in report['markdown']


def test_aba_requests_are_bounded_and_not_replayed_when_empty():
    result = fixture()
    config = {**CONFIG, 'keywords': ['one', 'two', 'three', 'four']}
    actions = keyword_proposals(config, result, evidence_index(config, result))
    assert len(actions) == 3
    for _, tool, args in actions:
        append(result, tool, {}, args)
    assert not keyword_proposals(config, result, evidence_index(config, result))
    result['calls'][-1]['status'] = 'unknown'
    assert not keyword_proposals(config, result, evidence_index(config, result))


def test_keyword_depth_invalid_ratio_and_wrong_marketplace_are_ignored():
    result = fixture()
    entry = append(result, 'keyword_aba_trend', {'series': {'top3ClickShare': [{'date': '2026-11-01', 'value': 45}]}},
                   {'marketplace': 'US', 'keyword': 'bike tent'})
    assert not series_data(CONFIG, result)
    entry['response']['series']['top3ClickShare'][0]['value'] = .45
    entry['arguments']['marketplace'] = 'DE'
    assert not series_data(CONFIG, result)


def test_review_size_is_validated_using_real_schema_parameter():
    with pytest.raises(ValueError, match='评论采样量超限'):
        guard_call({**CONFIG, 'review_limit': 10}, fixture(), 'enrichment', 'sellersprite', 'asin_review_list',
                   {'marketplace': 'US', 'asin': ASIN, 'size': 100}, {'type': 'object'})
