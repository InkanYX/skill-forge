from app.market_report import build_market_report

STUDY = {'title': '车棚研究', 'marketplace': 'US', 'notes': '用户猜测，尚未验证'}


def query(id='q1', section='overview', result=None, month='202610', **extra):
    return {'id': id, 'status': 'succeeded', 'provider': 'sellersprite', 'section': section,
            'arguments': {'categoryId': '1:2:3', 'currentMonth': month} if section != 'history' else {'categoryId': '1:2:3', 'dataRange': 'LAST_24_MONTHS'},
            'result': result or {}, 'tool': 'category.report.detail',
            'created_at': '2026-12-01', 'updated_at': '2026-12-01', **extra}


def report(queries):
    return build_market_report(STUDY, queries, 'sellersprite', '1:2:3', '2026-10')


def test_report_scope_latest_successful_zero_and_sources():
    result = report([
        query(result={'totalSales': 99}, created_at='2026-11-01'),
        query(id='latest', result={'totalSales': 0, 'totalRevenue': None}, reused_from='original'),
        query(id='wrong-category', result={'totalSales': 999}, arguments={'categoryId': '7:8', 'currentMonth': 202610}),
        query(id='wrong-month', month='202611', result={'totalSales': 888}),
        query(id='wrong-provider', provider='xiyou', result={'totalSales': 777}),
        query(id='failed', status='failed', result={'totalSales': 666}),
        query(id='unknown', status='unknown', result={'totalSales': 555}),
    ])
    assert result['sections'][0]['observations'] == ['统计销量：0。']
    assert len(result['sources']) == 1
    assert result['sources'][0]['id'] == 'latest'
    assert result['sources'][0]['reused_from'] == 'original'
    assert len(result['missing']) == 4
    assert result['notes'] == STUDY['notes']


def test_actual_month_mismatch_excluded_and_no_claims_from_empty_data():
    result = report([query(result={'dataMonth': '202611', 'totalSales': 9})])
    assert len(result['missing']) == 5 and result['warnings']
    assert not result['sources']
    assert len(report([query(result={'totalSales': True, 'avgPrice': 'NaN'})])['missing']) == 5


def test_trend_requires_contiguous_months_and_positive_baseline():
    points = [{'month': '202608', 'totalSales': 100}, {'month': '202610', 'totalSales': 200}]
    result = report([query(section='history', result={'monthlyList': points})])
    assert len(result['sections'][1]['observations']) == 1
    points[0]['month'] = '202609'
    result = report([query(section='history', result={'monthlyList': points})])
    assert '100.0%' in result['sections'][1]['observations'][1]
    points[0]['totalSales'] = 0
    assert len(report([query(section='history', result={'monthlyList': points})])['sections'][1]['observations']) == 1


def test_distributions_and_competition_keep_source_windows_and_sample_limits():
    result = report([
        query(section='distribution', result={'dataMonth': '202610', 'metrics': [
            {'metric': 'price', 'buckets': [{'label': '$100–200', 'salesShare': .6}, {'label': '$200–300', 'salesShare': .4}]}]},
              arguments={'categoryId': '1:2:3', 'dataMonth': '202610', 'topN': 100}),
        query(id='products', section='products', result={'items': [{'asin': 'B0001', 'sales': 0, 'reviews': 10}],
                                                        'periodStart': '2026-10-01', 'periodEnd': '2026-10-31'}),
    ])
    assert '$100–200' in result['sections'][2]['observations'][0]
    assert '60.0%' in result['sections'][2]['observations'][0]
    assert result['sections'][3]['available']
    assert next(s for s in result['sources'] if s['id'] == 'products')['period_end'] == '2026-10-31'


def test_xiyou_report_only_uses_selected_category_and_month():
    q = query(provider='xiyou', section='search', arguments={'cycleFilter': {'startDate': '2026-10-01'}},
              result={'status': 200, 'data': {'list': [
                  {'categoryId': '1', 'sales': {'value': 200}},
                  {'categoryId': '2', 'sales': {'value': 300}},
              ]}})
    result = build_market_report(STUDY, [q], 'xiyou', '2', '2026-10')
    assert result['sections'][0]['observations'] == ['月销量：300。']
    assert not build_market_report(STUDY, [q], 'xiyou', '2', '2026-11')['sources']
