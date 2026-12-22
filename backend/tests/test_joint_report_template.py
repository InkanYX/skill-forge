"""Reference template invariants and deterministic, zero-cost report fixtures."""
import copy

import pytest

from app.joint_research_report import make_report
from app.joint_report_template import TABLES, METRICS, VISUALS, PROFILE, months_between
from app.joint_report_validation import ReportValidationError
from test_joint_research import CONFIG, report_draft


def complete_fixture():
    config = {**CONFIG, 'title': '固定报表模板 · 本地模拟数据验收', 'topic': 'bike tent'}
    periods = months_between(config['start_month'], config['end_month'])
    products = [dict(asin=f'B00000000{i}', parentAsin=f'B10000000{i}', brand=f'测试品牌{i}', price=50+i,
        sales=100*i, revenue=5000*i, rating=4.5) for i in range(1, 4)]
    def call(identifier, response, tool='family_snapshot', arguments=None):
        return {'id': identifier, 'status': 'succeeded', 'provider': 'xiyou', 'tool': tool,
            'arguments': arguments or {'country': 'US'}, 'created_at': '2026-12-17T08:00:00Z', 'billing': {'cost_credits': 1}, 'response': response}
    calls = [call('C001', {'period': '近30天', 'scope': 'family', 'items': products})]
    draft = {'summary': '这是用于验收版式的模拟数据，不是实际市场研究。', 'verdict': '证据不足',
        'sections': [], 'products': [], 'charts': [], 'tables': [], 'highlights': [], 'family_panel': []}
    for i, product in enumerate(products):
        fields = {name: f'C001#/items/{i}/{source}' for name, source in [('asin','asin'),('parent_asin','parentAsin'),('brand','brand'),('price','price'),('sales','sales'),('rating','rating')]}
        draft['products'].append({'fields': fields})
        identifier = f'C{i+2:03d}'
        history = [{'date': month, 'sales': (mi+1)*10*(i+1), 'revenue': (mi+1)*500*(i+1)} for mi, month in enumerate(periods) if not (i == 2 and mi < 2)]
        calls.append(call(identifier, {'history': history}, 'family_monthly', {'country':'US','asin': product['parentAsin']}))
        draft['family_panel'].append({
            'asin_ref': fields['asin'], 'parent_ref': fields['parent_asin'], 'brand_ref': fields['brand'], 'price_ref': fields['price'],
            'sales_ref': fields['sales'], 'revenue_ref': f'C001#/items/{i}/revenue', 'period_ref': 'C001#/period', 'scope_ref': 'C001#/scope',
            'monthly': [{'date_ref':f'{identifier}#/history/{mi}/date', 'sales_ref':f'{identifier}#/history/{mi}/sales', 'revenue_ref':f'{identifier}#/history/{mi}/revenue'} for mi in range(len(history))]})
    keyword_response = {'word':'bike tent','current':12000,'previous':15000,'last':900,'peak':1400,
        'months': [{'date': month, 'volume': 800+mi*35} for mi,month in enumerate(periods)]}
    calls.append({**call('C005', keyword_response, 'keyword_trend'), 'provider': 'sellersprite'})
    draft['charts'].append({'slot':'keyword_history', 'chapter':'demand', 'title':'核心词月搜索量 · 卖家精灵', 'unit':'次数', 'kind':'line',
        'note':'本地模拟数据，按月原始来源。', 'series':[{'name':'bike tent', 'points':[{'label_ref':f'C005#/months/{mi}/date', 'ref':f'C005#/months/{mi}/volume'} for mi in range(len(periods))]}]})
    rows = {}
    for spec in TABLES:
        slot, chapter, title = spec[:3]
        values = {key: '测试分析依据' for key, _ in spec[3:]}
        if slot == 'keyword_demand': values = {'keyword':'bike tent','current':12000,'previous':15000,'yoy':-20,'last':900,'peak':1400}
        if slot == 'competitor_compare': values = dict(brand_asin='测试品牌1 / B000000001',price=51,xiyou_sales=100,seller_sales=110,rating_reviews='4.5 / 200',rank=25)
        if slot == 'traffic': values = dict(asin='B000000001',organic=65,paid=35,change=-12)
        rows[slot] = values
        draft['tables'].append({'slot':slot,'chapter':chapter,'title':title,'note':'本地模拟数据，仅验收显示。',
            'columns':[{'key':key,'label':label} for key,label in spec[3:]], 'rows':[{'cells':{key:{'ref':f'C006#/{slot}/{key}'} for key in values}}]})
    calls.append(call('C006', rows, 'template_fixture'))
    for chapter in ('decision','scope','sales','demand','competitors','reviews','traffic','strategy','limitations','sources'):
        draft['sections'].append({'chapter':chapter,'title':'证据解释与决策影响','body':'这是本地模拟数据。实际报告必须根据原始证据解释结果、限制与进入条件。','refs':['C001#/items/0']})
    draft['sections'].append({'chapter':'competitors','slot':'new_entries','title':'新品信号','body':'暂无充分证据将新品当作成功案例。','refs':['C001#/items/0']})
    result = {'calls':calls,'usage':{'sellersprite':1,'xiyou':5},'selected_asins':[p['asin'] for p in products], 'collection_complete':True}
    return config, result, draft


def test_fixed_reference_sections_slots_columns_and_offline_visuals():
    config,result,draft = complete_fixture()
    r = make_report(config,result,draft)
    assert r['profile'] == PROFILE
    assert [m['slot'] for m in r['template_metrics']] == [m[0] for m in METRICS]
    assert [v['slot'] for v in r['template_overview']] == [v[0] for v in VISUALS]
    assert [t['slot'] for t in r['template_tables']] == [t[0] for t in TABLES]
    assert [m['value'] for m in r['template_metrics']] == [4590, 229500, pytest.approx(-20), 100]
    assert [m['value'] for m in r['representative_family_metrics']] == [600, 30000]
    assert r['html'].count('data-visual-slot="sales_history"') == 1
    assert r['html'].count('data-visual-slot="keyword_history"') == 1
    assert r['html'].count('data-visual-slot="brand_share"') == 1
    assert '<svg' in r['html'] and 'brand-track' in r['html']
    assert '市场吸引力' not in r['html']
    assert not __import__('re').search(r'<(?:script|link)[^>]+(?:src|href)="https?://',r['html'])
    for spec in TABLES:
        table = next(t for t in r['template_tables'] if t['slot'] == spec[0])
        assert [(c['key'],c['label']) for c in table['columns']] == list(spec[3:])
        if spec[1] != 'sources':
            assert all(label in r['html'] and label in r['markdown'] for _,label in spec[3:])
    assert r['html'].count('<article class="report-chapter"') == 8
    assert 'id="chapter-limitations"' not in r['html'] and 'id="chapter-sources"' not in r['html']
    assert '新入场信号：可跟踪，暂不视为成功案例' in r['html']
    assert '3个去重家族' in r['html']


def test_fixed_panel_excludes_incomplete_family_without_filling_zero():
    config,result,draft = complete_fixture()
    r = make_report(config,result,draft)
    chart = r['charts'][r['template_overview'][0]['index']]
    assert all(p['value'] is None for p in chart['series'][0]['points'])  # no category total
    assert chart['series'][1]['points'][0]['value'] == 30
    assert chart['series'][1]['points'][2]['value'] == 180
    assert '已选家族销量合计' in chart['series'][1]['name']
    assert r['template_tables'][1]['rows'][2]['fixed_sales']['value'] == 90
    assert r['template_tables'][1]['rows'][0]['families']['value'] == 2
    brand = r['charts'][r['template_overview'][2]['index']]
    assert [p['value'] for p in brand['series'][0]['points']] == pytest.approx([50,100/3,100/6])
    assert sum(p['value'] for p in brand['series'][0]['points']) == pytest.approx(100)


def test_missing_evidence_keeps_all_reference_slots_and_never_relabels_asin_kpis():
    config,result,draft = complete_fixture()
    draft.update(charts=[],tables=[],highlights=[],family_panel=[])
    r = make_report(config,result,draft)
    assert len(r['template_tables']) == 14
    assert all(t['missing'] for t in r['template_tables'] if t['slot'] not in ('sources', 'market_concentration'))
    assert r['sample_brand_coverage']['covered'] == 0
    assert r['sample_brand_coverage']['selected'] == 3
    assert len(r['template_tables'][-1]['rows']) == len(result['calls'])
    assert all(m['value'] is None for m in r['template_metrics'])
    assert all(v['index'] is None for v in r['template_overview'] if v['slot'] != 'brand_share')
    assert r['html'].count('data-visual-slot=') >= 3
    assert r['html'].count('class="chart-missing"') == 2
    assert '尚未取得同口径聚合证据' in r['html']


@pytest.mark.parametrize('mutation,match', [
    ('duplicate','重复'), ('child_scope','父体'), ('wrong_period','近30天'), ('mixed_source','不同来源'),
    ('foreign_asin','本次选择'), ('cross_record','同一商品'), ('child_history','父体ASIN'), ('cross_month','同一来源记录'),
])
def test_aggregation_rejects_ambiguous_scope_and_cross_source_data(mutation,match):
    config,result,draft = complete_fixture()
    if mutation == 'duplicate': draft['family_panel'].append(copy.deepcopy(draft['family_panel'][0]))
    if mutation == 'child_scope': result['calls'][0]['response']['scope'] = 'child'
    if mutation == 'wrong_period': result['calls'][0]['response']['period'] = '最近7天'
    if mutation == 'mixed_source': result['calls'][2]['provider'] = 'sellersprite'
    if mutation == 'foreign_asin': result['selected_asins'].pop()
    if mutation == 'cross_record': draft['family_panel'][0]['sales_ref'] = 'C001#/items/1/sales'
    if mutation == 'child_history': result['calls'][1]['arguments']['asin'] = 'B000000001'
    if mutation == 'cross_month': draft['family_panel'][0]['monthly'][0]['sales_ref'] = 'C002#/history/1/sales'
    with pytest.raises(ReportValidationError,match=match): make_report(config,result,draft)


def test_missing_revenue_is_never_estimated_from_current_price():
    config,result,draft = complete_fixture()
    for row in draft['family_panel']: row.pop('revenue_ref')
    r = make_report(config,result,draft)
    assert r['template_metrics'][0]['value'] == 4590
    assert r['representative_family_metrics'][0]['value'] == 600
    assert r['template_metrics'][1]['value'] == 229500  # monthly source revenue still exists
    for row in draft['family_panel']:
        for point in row['monthly']: point.pop('revenue_ref', None)
    assert make_report(config,result,draft)['template_metrics'][1]['value'] is None


def test_family_table_retains_selected_products_without_recent_sales_evidence():
    config,result,draft = complete_fixture()
    extra = {'asin':'B000000004','parentAsin':'B100000004','brand':'缺近期销量的品牌','price':70}
    result['calls'][0]['response']['items'].append(extra)
    result['selected_asins'].append(extra['asin'])
    draft['products'].append({'fields':{'asin':'C001#/items/3/asin','parent_asin':'C001#/items/3/parentAsin','brand':'C001#/items/3/brand','price':'C001#/items/3/price'}})
    r = make_report(config,result,draft)
    assert len(r['template_families']) == 4
    assert r['template_families'][-1]['sales']['value'] is None
    assert '缺近期销量的品牌' in r['html'] and '缺近期销量的品牌' in r['markdown']
    assert r['template_metrics'][0]['value'] == 4590
    assert r['representative_family_metrics'][0]['value'] == 600


def test_sample_and_family_tables_share_the_same_values_across_html_and_markdown():
    config,result,draft = complete_fixture()
    r = make_report(config,result,draft)
    assert '3个去重家族 · 可搜索明细' in r['markdown']
    assert len(r['template_tables'][-1]['rows']) == len(r['sources'])
    assert 'research_data.json' in r['html']
    assert '固定完整家族销量' in r['markdown']


def test_single_family_chart_cannot_be_relabelled_as_sample_total_in_legacy_drafts():
    config,result,draft = complete_fixture()
    draft['family_panel'] = []
    draft['tables'] = []
    draft['charts'] = [{'chapter':'sales','title':'代表商品父体月销量历史','kind':'line','unit':'件',
        'series':[{'name':'某代表父体','points':[{'label_ref':'C002#/history/0/date','ref':'C002#/history/0/sales'}]}]}]
    r = make_report(config,result,draft)
    assert r['template_overview'][0]['index'] is None
    assert '代表商品父体月销量历史' in r['html'] # preserved as supporting evidence


def test_no_complete_family_and_missing_month_are_not_drawn_as_zero():
    config,result,draft = complete_fixture()
    for row in draft['family_panel']: row['monthly'] = row['monthly'][1:]
    r = make_report(config,result,draft)
    chart = r['charts'][r['template_overview'][0]['index']]
    assert chart['series'][0]['points'][0]['value'] is None
    assert chart['series'][1]['points'][0]['value'] is None
    assert all(row['fixed_sales']['value'] is None for row in r['template_tables'][1]['rows'])


def test_reference_content_is_escaped_in_svg_and_tables():
    config,result,draft = complete_fixture()
    result['calls'][0]['response']['items'][0]['brand'] = '<img src=x onerror=alert(1)>'
    r = make_report(config,result,draft)
    assert '<img src=x' not in r['html']
    assert '&lt;img src=x' in r['html']


def test_template_profile_is_always_loaded_with_research_skill():
    from app.joint_research import skill_bundle, REPORT_CONTRACT
    assert PROFILE in skill_bundle()['instructions']
    assert PROFILE in REPORT_CONTRACT
    assert all(spec[0] in REPORT_CONTRACT for spec in TABLES)
