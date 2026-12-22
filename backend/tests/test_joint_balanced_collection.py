import copy

from app.joint_enrichment_plan import next_call
from app.joint_report_data import evidence_index
from app.joint_research_report import make_report
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN, PARENT, db, job, read


def catalog():
    tools = ('asin_detail', 'keyword_batch_info', 'keyword_trend', 'asin_sales_trend', 'asin_review_list')
    fields = ('marketplace', 'asins', 'asin', 'keywords', 'keyword', 'metrics', 'granularity', 'dateRange', 'monthRange', 'page', 'size', 'sortField', 'sortOrder')
    return {'sellersprite': {tool: {'inputSchema': {'type': 'object', 'properties': {key: {} for key in fields},
        'additionalProperties': False}} for tool in tools}, 'xiyou': {}}


def test_missing_dimensions_are_scheduled_without_model_and_without_repeating_queries():
    result = fixture()
    selected = ASIN
    sequence = []
    for i in range(6):
        choice = next_call(CONFIG, result, catalog(), evidence_index(CONFIG, result))
        if choice is None:
            break
        call = choice['call']
        sequence.append(call['tool'])
        result['calls'].append({'id': f'X{i}', **call, 'status': 'succeeded', 'response': {}, 'collection_round': 0})
    assert sequence == ['keyword_batch_info', 'keyword_trend', 'asin_review_list', 'asin_sales_trend']
    assert all(c.get('arguments', {}).get('asin', selected) == selected for c in result['calls'] if c['tool'] == 'asin_review_list')


def test_reviews_not_starved_by_many_family_histories_and_empty_parent_uses_child_once():
    result = fixture()
    config = {**CONFIG, 'keywords': []}
    result['calls'][1]['arguments']['asin'] = PARENT
    result['calls'][1]['response']['series']['parentSales'] = []
    result['calls'].append({'id': 'K', 'provider': 'sellersprite', 'tool': 'keyword_batch_info', 'arguments': {}, 'status': 'succeeded', 'response': {}})
    choice = next_call(config, result, catalog(), evidence_index(config, result))
    assert choice['call']['tool'] == 'asin_review_list'  # histories already attempted
    result['calls'].append({'id': 'R', **choice['call'], 'status': 'succeeded', 'response': {}})
    choice = next_call(config, result, catalog(), evidence_index(config, result))
    assert choice['call']['tool'] == 'asin_sales_trend'
    assert choice['call']['arguments']['asin'] == ASIN
    result['calls'].append({'id': 'H', **choice['call'], 'status': 'succeeded', 'response': {'series': {'parentSales': []}}})
    assert next_call(config, result, catalog(), evidence_index(config, result)) is None


def test_unsupported_required_schema_falls_back_without_guessing():
    catalogs = catalog()
    for tool in catalogs['sellersprite'].values():
        tool['inputSchema']['required'] = ['unimplemented_required_field']
    assert next_call(CONFIG, fixture(), catalogs, evidence_index(CONFIG, fixture())) is None


def test_variant_observations_remain_separate_from_family_totals_and_display_as_charts():
    result = fixture()
    call = result['calls'][0]
    call['tool'] = 'asin_list'
    call['response']['dataMode'] = 'NEAR_30_DAYS'
    call['response']['items'][0].update(monthlySales=120, monthlyRevenue=8000,
        monthlySalesScope='representative_variant', currency='USD', price=99)
    report = make_report(CONFIG, result, draft())
    assert report['template_metrics'][0]['value'] == 100  # historical family sales, not variant snapshot
    metric = report['observed_variant_metrics'][0]
    assert metric['value'] == 120 and '代表变体' in metric['label']
    assert report['observed_variant_metrics'][1]['value'] == 8000  # not 120*99
    assert 'data-derived-chart="competitor_compare-price"' in report['html']
    assert '<details class="report-chapter sample-table">' in report['html']
    assert 'data-detail-slot="parent_history"' in report['html']
    assert '来源提供的是代表变体销量' in report['html']
    assert '代表变体销量，非家族合计' in report['html']
    assert '所选样本品牌销量占比（覆盖1/1）' in report['html']


def test_duplicate_reviews_across_queries_not_counted_twice():
    result = fixture()
    raw = {'reviews': [{'reviewId': 'same-review', 'content': 'useful', 'star': 5, 'date': '2026-01-01'}]}
    result['calls'].extend([{'id': str(i), 'tool': 'asin_review_list', 'provider': 'sellersprite',
        'status': 'succeeded', 'arguments': {'asin': ASIN}, 'response': copy.deepcopy(raw)} for i in range(2)])
    assert len(evidence_index(CONFIG, result)['reviews']) == 1


def test_collection_executes_three_known_actions_with_only_one_model_completion(db):
    import json
    from sqlalchemy.orm import Session
    from app.market_insights import MarketQuery
    from app.joint_research import process_joint
    identifier = job(db)
    result = fixture()
    result['phase'] = 'enrichment'
    for call in result['calls']:
        call['key'] = call['id']
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        row.result = json.dumps(result)
        session.commit()

    class Source:
        executed = []
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def catalog(self): return catalog()['sellersprite']
        def call(self, tool, args):
            self.executed.append(tool)
            return {'billing': {'chargedUnits': 1}, 'items': [], 'reviews': []}

    class Other(Source):
        def catalog(self): return {'get_asin_traffic': {'inputSchema': {'type': 'object'}}}

    turns = []
    def model(system, payload):
        turns.append(payload)
        return {'complete': True, 'notes': '已均衡采样，当前返回没有更多有效资料。',
                'unavailable': {r['slot']: '已尝试来源，研究期数据覆盖不足。' for r in payload['report_requirements'] if not r['complete']}}

    process_joint(db, identifier, clients={'sellersprite': Source, 'xiyou': Other}, model=model)
    status, saved, error = read(db, identifier)
    assert status == 'partial', error
    assert Source.executed == ['keyword_batch_info', 'keyword_trend', 'asin_review_list', 'asin_sales_trend']
    assert len(turns) == 1
    assert all(c['selection'] == 'local_balanced_plan' for c in saved['calls'][4:])
