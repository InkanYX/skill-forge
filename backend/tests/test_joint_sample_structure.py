import copy

from app.joint_research_report import make_report
from app.joint_research import evidence_ref
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG


def table(report, slot):
    return next(t for t in report['template_tables'] if t['slot'] == slot)


def selected_fixture():
    result = fixture()
    result['selected_asins'] = [f'B{i:09}' for i in range(14)]
    rows = [{'asin': a, 'parentAsin': f'P{i:09}', 'brand': f'Brand{i%12}',
        'price': 100+i*10, 'currency': 'USD', 'rating': 4+i%2*.6,
        'monthlySales': i*10, 'monthlySalesScope': 'representative_variant'}
        for i, a in enumerate(result['selected_asins'])]
    result['calls'][0]['response'] = {'items': rows}
    discovery = copy.deepcopy(result['calls'][0])
    discovery.update(id='C005', tool='asin_list', response={'items': rows[:2], 'dataMode': 'NEAR_30_DAYS'})
    result['calls'].append(discovery)
    return result


def test_all_fourteen_selected_families_twelve_brands_not_only_two_dated_rows():
    result = selected_fixture()
    report = make_report(CONFIG, result, draft())
    assert report['sample_brand_coverage']['covered'] == 14
    assert report['sample_brand_coverage']['brands'] == 12
    assert '未提供统计周期' in report['sample_brand_coverage']['period']
    charts = [c for c in report['charts'] if c.get('slot') == 'brand_share']
    assert len(charts) == 1
    points = charts[0]['series'][0]['points']
    assert len(points) == 12
    assert sum(p['value'] for p in points) == 100
    assert '覆盖14/14' in charts[0]['note']
    assert len([r for r in table(report, 'market_concentration')['rows'] if r['dimension']['value'] == '所选样本品牌']) == 12
    assert report['sample_structure_coverage']['price']['covered'] == 14
    assert report['sample_structure_coverage']['rating']['covered'] == 14
    for t in report['template_tables']:
        for row in t['rows']:
            for c in row.values():
                for ref in c['refs']: evidence_ref(result['calls'], ref)


def test_unselected_and_sibling_do_not_inflate_and_missing_is_not_zero():
    result = selected_fixture()
    rows = result['calls'][0]['response']['items']
    sibling = copy.deepcopy(rows[0]); sibling.update(asin='B999999999', monthlySales=99999, price=99999)
    rows.append(sibling)
    result['selected_asins'].append(sibling['asin'])
    rows.append({'asin': 'B888888888', 'brand': 'Unselected', 'price': 99999, 'currency': 'USD', 'rating': 1})
    for k in ('price', 'rating', 'monthlySales'): rows[3].pop(k)
    report = make_report(CONFIG, result, draft())
    assert report['sample_brand_coverage']['selected'] == 14
    assert report['sample_brand_coverage']['covered'] == 13
    assert report['sample_structure_coverage']['price']['covered'] == 13
    brand = next(r for r in table(report, 'market_concentration')['rows'] if r['name']['value'] == 'Brand3')
    assert brand['sales']['value'] is None
    assert brand['salesShare']['value'] is None
    assert '未取得' in report['html']
    assert 'Unselected' not in str(table(report, 'market_structure'))


def test_different_periods_never_combine_and_known_period_wins_tie():
    result = selected_fixture()
    result['calls'][0]['response']['items'] = result['calls'][0]['response']['items'][:2]
    report = make_report(CONFIG, result, draft())
    assert report['sample_brand_coverage']['period'] == '近30天'
    assert report['sample_brand_coverage']['covered'] == 2
    assert '覆盖2/14' in next(c for c in report['charts'] if c.get('slot')=='brand_share')['note']


def test_unknown_currency_and_invalid_rating_not_counted():
    result = selected_fixture()
    rows = result['calls'][0]['response']['items']
    rows[0].pop('currency'); rows[1]['currency'] = 'EUR'; rows[2]['rating'] = 9
    report = make_report(CONFIG, result, draft())
    assert report['sample_structure_coverage']['price']['covered'] == 12
    assert report['sample_structure_coverage']['rating']['covered'] == 13
