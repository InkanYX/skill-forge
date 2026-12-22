import copy

from app.joint_enrichment_plan import next_call
from app.joint_keyword_data import keyword_evidence, targets, trend_words
from app.joint_market_data import category_node, evidence, proposals
from app.joint_report_data import evidence_index, requirements
from app.joint_research_report import make_report
from test_joint_balanced_collection import catalog
from test_joint_keyword_collection import call
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN

CATEGORY = '2972638011:13400641:13400671'


def market_fixture():
    config = {**CONFIG, 'category': 'storage shed', 'end_month': '2026-01'}
    result = fixture()
    call(result, 'category_search', [{'categoryId': '1055398:3610841', 'name': 'Storage & Organization', 'productCount': 99999},
        {'categoryId': CATEGORY, 'name': 'Patio:Storage Sheds', 'productCount': 2583}], {'marketplace': 'US'})
    call(result, 'category_report_detail', [], {'marketplace': 'US', 'categoryId': CATEGORY, 'dataRange': 'LAST_30_DAYS'})
    result['calls'][-1]['response'] = {'data': {'categoryId': CATEGORY, 'totalSales': 20000,
        'totalRevenue': 2500000, 'currency': 'USD', 'sampleProducts': 100}}
    call(result, 'category_report_detail', [], {'marketplace': 'US', 'categoryId': CATEGORY, 'dataRange': 'LAST_24_MONTHS'})
    result['calls'][-1]['response'] = {'data': {'currency': 'USD', 'monthlyList': [
        {'statMonth': 202512, 'totalSales': 15000, 'totalRevenue': 2000000},
        {'statMonth': 202601, 'totalSales': 0, 'totalRevenue': 0},
        {'statMonth': 202602, 'totalSales': 19000, 'totalRevenue': 2600000}]}}
    return config, result


def test_actual_market_source_and_family_history_are_separate_with_refs():
    config, result = market_fixture()
    report = make_report(config, result, draft())
    assert [m['value'] for m in report['template_metrics'][:2]] == [100, 0]
    assert report['template_metrics'][0]['label'] == '所选家族总销量'
    assert report['template_metrics'][1]['coverage']['complete'] is False
    assert report['market_evidence']['recent']['sales']['value'] == 20000
    assert report['template_metrics'][0]['refs'] == ['C002#/series/parentSales/0/value', 'C002#/series/parentSales/1/value']
    table = next(t for t in report['template_tables'] if t['slot'] == 'monthly_sales')
    assert [r['market_sales']['value'] for r in table['rows']] == [15000, 0]
    assert [r['sales']['value'] for r in table['rows']] == [100, 0]
    chart = report['charts'][report['template_overview'][0]['index']]
    assert chart['series'][0]['points'][0]['value'] == 15000
    assert chart['series'][1]['points'][0]['value'] == 100
    assert len(chart['series'][0]['points']) == 2  # outside research window excluded
    assert chart['series'][0]['points'][1]['value'] == 0  # real zero is valid


def test_missing_market_is_not_replaced_with_selected_family_or_variant_sales():
    config, result = market_fixture()
    result['calls'] = result['calls'][:5]
    result['calls'][0]['response'].update(dataMode='NEAR_30_DAYS')
    result['calls'][0]['response']['items'][0].update(monthlySales=500,
        monthlySalesScope='representative_variant', monthlyRevenue=10000, currency='USD')
    report = make_report(config, result, draft())
    assert report['template_metrics'][0]['value'] == 100
    assert report['market_evidence']['recent'] is None
    assert report['observed_variant_metrics'][0]['value'] == 500
    kpis = report['html'].split('<div class="kpis">')[1].split('</div><p')[0]
    assert '近30天代表变体样本销量' not in kpis


def test_market_selection_uses_exact_leaf_not_first_broad_search_result():
    config, result = market_fixture()
    assert category_node(config, result)['id'] == CATEGORY
    result['calls'][4]['response']['data']['list'].append({
        'categoryId': CATEGORY+':123', 'name': 'Patio:Storage Sheds:Accessories', 'productCount': 100})
    assert category_node(config, result) is None


def test_ambiguous_similarly_named_nodes_are_not_joined_or_guessed():
    config, result = market_fixture()
    result['calls'][4]['response']['data']['list'].append({
        'categoryId': '123:456:789', 'name': 'Other:Storage Sheds', 'productCount': 100})
    assert category_node(config, result) is None
    assert all(action[1] != 'category_report_detail' for action in proposals(config, result))


def test_scoped_asins_archived_month_and_wrong_site_cannot_become_market_total():
    for mutation in ('asins', 'month', 'site', 'response_category'):
        config, result = market_fixture()
        entry = result['calls'][5]
        if mutation == 'asins': entry['arguments']['asins'] = [ASIN]
        if mutation == 'month': entry['response']['data']['dataMonth'] = '202601'
        if mutation == 'site': entry['arguments']['marketplace'] = 'DE'
        if mutation == 'response_category': entry['response']['data']['categoryId'] = '111:222'
        assert evidence(config, result)['recent'] is None, mutation


def test_unknown_currency_is_not_treated_as_usd_and_missing_is_not_zero():
    config, result = market_fixture()
    result['calls'][5]['response']['data']['currency'] = 'EUR'
    result['calls'][6]['response']['data'].pop('currency')
    result['calls'][6]['response']['data']['monthlyList'][1]['totalSales'] = None
    report = make_report(config, result, draft())
    assert report['template_metrics'][0]['value'] == 100
    assert report['market_evidence']['recent']['currency'] == 'EUR'
    assert report['template_metrics'][1]['value'] == 0
    assert report['market_evidence']['monthly']['2026-01']['sales']['value'] is None
    assert report['market_evidence']['monthly']['2025-12']['revenue']['value'] is None


def test_market_calls_once_per_round_and_latest_saved_query_can_be_refreshed():
    config, result = market_fixture()
    assert not proposals(config, result)
    result['calls'][6]['status'] = 'unknown'
    assert not proposals(config, result)  # no accidental paid replay
    result['collection_round'] = 1
    actions = proposals(config, result)
    assert [a[2]['dataRange'] for a in actions] == ['LAST_30_DAYS', 'LAST_24_MONTHS']
    assert all('asins' not in a[2] and 'currentMonth' not in a[2] for a in actions)


def test_missing_category_gets_one_bounded_lookup_not_wrong_total_or_repeated_queries():
    result = fixture()
    actions = proposals(CONFIG, result)
    assert len(actions) == 1 and actions[0][1] == 'category_search'
    provider, tool, args = actions[0]
    call(result, tool, [], args, provider)
    assert not proposals(CONFIG, result)


def test_market_calls_scheduled_before_optional_keyword_enrichment_with_schema_guard():
    config, result = market_fixture()
    result['calls'] = result['calls'][:5]
    tools = catalog()
    tools['sellersprite']['category_report_detail'] = {'inputSchema': {'type': 'object',
        'properties': {k: {} for k in ('marketplace', 'categoryId', 'dataRange')},
        'required': ['marketplace', 'categoryId'], 'additionalProperties': False}}
    chosen = next_call(config, result, tools, evidence_index(config, result))['call']
    assert chosen['tool'] == 'category_report_detail'
    assert chosen['arguments']['categoryId'] == CATEGORY


def test_eight_visible_chapters_legacy_audit_preserved_and_billing_still_shown():
    config, result = market_fixture()
    report = make_report(config, result, draft())
    assert len(report['chapters']) == 10  # historical ID compatibility only
    assert report['html'].count('<article class="report-chapter"') == 8
    for chapter in ('limitations', 'sources'):
        assert f'id="chapter-{chapter}"' not in report['html']
        assert f'href="#chapter-{chapter}"' not in report['html']
    assert '## 9.' not in report['markdown'] and '## 10.' not in report['markdown']
    assert 'research_data.json' in report['html'] and 'class="billing"' in report['html']
    assert report['sources'] and report['limitations']


def test_expanded_core_keywords_exclude_brands_and_unrelated_words_and_are_bounded():
    result = fixture()
    call(result, 'keyword_related_list', [{'keyword': f'outdoor bike tent {i}', 'searchVolume': 1000-i}
         for i in range(20)]+[{'keyword': 'test bike tent', 'searchVolume': 999999},
                             {'keyword': 'umbrella', 'searchVolume': 999999}], {'seedKeyword': 'bike tent'})
    data = keyword_evidence(result)
    words = trend_words(CONFIG, result, data)
    assert len(words) == len(CONFIG['keywords'])+1+4
    assert words[:2] == ['bike tent', 'bike storage tent']
    assert 'test bike tent' not in words and 'umbrella' not in words
    assert 'test bike tent' not in targets(CONFIG, data)


def test_expanded_core_trends_are_queried_and_months_bound_to_report():
    result = fixture()
    call(result, 'keyword_related_list', [{'keyword': 'outdoor bike tent', 'searchVolume': 900}], {'seedKeyword': 'bike tent'})
    entry = copy.deepcopy(result['calls'][2]); entry['id'] = 'C006'
    entry['arguments']['keyword'] = 'outdoor bike tent'
    result['calls'].append(entry)
    report = make_report(CONFIG, result, draft())
    chart = report['charts'][report['template_overview'][1]['index']]
    assert 'outdoor bike tent' in {s['name'] for s in chart['series']}
    row = next(r for r in report['template_tables'] if r['slot'] == 'keyword_demand')['rows'][-1]
    assert row['keyword']['value'] == 'outdoor bike tent' and row['peak']['value'] == 1000
    assert any('outdoor bike tent:' in m for r in requirements(CONFIG, result)
               if r['slot'] == 'keyword_history' for m in r['missing'])


def test_expanded_history_does_not_starve_first_family_review():
    result = fixture()
    call(result, 'keyword_related_list', [{'keyword': 'outdoor bike tent', 'searchVolume': 900}], {'seedKeyword': 'bike tent'})
    # Existing core word requests are tried, and basic snapshots have been queried.
    call(result, 'keyword_batch_info', [], {'keywords': ['bike tent', 'bike storage tent', 'outdoor bike tent']})
    entry = copy.deepcopy(result['calls'][2]); entry['id'] = 'C007'
    entry['arguments']['keyword'] = 'bike storage tent'; result['calls'].append(entry)
    assert next_call(CONFIG, result, catalog(), evidence_index(CONFIG, result))['call']['tool'] == 'asin_review_list'
