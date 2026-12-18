import copy

from app.joint_report_data import requirements
from app.joint_research import report_context
from app.joint_research_report import make_report
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN, PARENT


def table(report, slot):
    return next(t for t in report['template_tables'] if t['slot'] == slot)


def test_existing_data_fills_placeholder_cells_and_shows_partial_status():
    result = fixture()
    result['calls'][0]['response']['items'][0].update(rating=4.1, reviewCount=2434, price=83.99)
    result['calls'].append(dict(id='C005', tool='keyword_batch_info', provider='sellersprite', status='succeeded',
        arguments={}, created_at='2026-12-17T09:01:00Z', response={'items':[{'keyword':'bike tent','searchVolume':11577,'bid':1.06,'products':1870}]}))
    content = draft()
    content['tables'] = [{'slot':'keywords','chapter':'traffic','columns':[{'key':k,'label':k} for k in ('keyword','searches','cpc','difficulty','advice')],
        'rows':[{'cells':{'keyword':{'ref':'C005#/items/0/keyword'},'advice':{'text':'根据转化验证投放','refs':['C005#/items/0']}}}]}]
    report = make_report(CONFIG,result,content)
    row = table(report,'competitor_compare')['rows'][0]
    assert row['rating_reviews']['value'] == '4.1 / 2434'
    assert row['price']['value'] == 83.99
    row = table(report,'keywords')['rows'][0]
    assert row['searches']['value'] == 11577 and row['cpc']['value'] == 1.06
    assert row['difficulty']['value'] is None  # product count is not a difficulty score
    assert row['advice']['value'] == '根据转化验证投放'
    assert report['data_status']=='partial'
    assert '阶段性报告' in report['html'] and '阶段性报告' in report['markdown']


def test_partial_model_table_does_not_hide_available_months_or_traffic():
    result=fixture(); content=draft()
    content['tables']=[{'slot':'monthly_sales','chapter':'sales','columns':[{'key':'month','label':'月份'},{'key':'sales','label':'销量'}],
        'rows':[{'cells':{'month':{'ref':'C002#/series/parentSales/0/date'},'sales':{'ref':'C002#/series/parentSales/0/value'}}}]}]
    report=make_report({**CONFIG,'end_month':'2026-01'},result,content)
    assert [r['sales']['value'] for r in table(report,'monthly_sales')['rows']]==[100,0]
    assert all(r['families']['value']==1 for r in table(report,'monthly_sales')['rows'])


def test_parent_change_data_stays_visible_without_unsafe_aggregation():
    result=fixture()
    result['calls'][1]['response']['parentChangeHis']=[{'date':'2026-01-01','parentAsin':PARENT}]
    report=make_report(CONFIG,result,draft())
    assert table(report,'monthly_sales')['missing']
    rows=table(report,'parent_history')['rows']
    assert len(rows)==2 and rows[0]['parent_sales']['value']==100
    assert rows[1]['parent_sales']['value']==0


def test_review_sample_of_one_family_does_not_claim_complete_market_coverage():
    result=fixture()
    second='B000000002'
    result['selected_asins'].append(second)
    result['calls'][0]['response']['items'].append({'asin':second,'parentAsin':second})
    result['calls'].append(dict(id='C005',tool='asin_review_list',status='succeeded',provider='sellersprite',
        arguments={'asin':ASIN},response={'reviews':[{'date':'2026-01-01','star':s,'content':'feedback'} for s in (1,5)]}))
    reviews=next(r for r in requirements(CONFIG,result) if r['slot']=='reviews')
    assert reviews['missing']==[second+':未采样评论']


def test_discovery_cursor_is_missing_until_followed():
    result=fixture()
    first=result['calls'][0]; first['tool']='asin_list'; first['arguments']['page']={'cursor':0,'size':40}
    first['response']['page']={'hasMore':True,'nextCursor':40}
    assert not requirements(CONFIG,result)[0]['complete']
    next_page=copy.deepcopy(first); next_page['id']='C005'
    next_page['arguments']['page']['cursor']=40; next_page['response']['page']={'hasMore':False}
    result['calls'].append(next_page)
    assert requirements(CONFIG,result)[0]['complete']


def test_large_context_is_compiled_locally_without_preparation_model_calls():
    import json
    result = fixture()
    result['calls'][0]['response']['long_text'] = 'x'*250000
    before = copy.deepcopy(result['calls'])
    def forbidden(*args):
        raise AssertionError('preparation must not call model')
    context = report_context(result, CONFIG, forbidden, lambda: None)
    assert len(json.dumps(context, ensure_ascii=False)) < 190000
    assert result['calls'] == before
    assert context['coverage']['preparation_model_calls'] == 0
    assert any(row['slot'] == 'parent_history' for row in context['table_rows'])
    assert table(make_report(CONFIG, result, draft()), 'parent_history')['rows']


def test_review_sampling_is_bounded_balanced_and_declared():
    import json
    result = fixture()
    result['calls'].append(dict(id='C005', tool='asin_review_list', status='succeeded',
        provider='sellersprite', created_at='2026-12-17T09:01:00Z', arguments={'asin': ASIN}, response={'reviews': [
            {'reviewId': str(i), 'date': '2026-01-01', 'star': 1 if i < 200 else 5,
             'content': str(i)+' feedback '*200} for i in range(300)]}))
    context = report_context(result, CONFIG, None, lambda: None)
    assert context['coverage']['reviews_available'] == 300
    assert 0 < context['coverage']['reviews_sent'] < 300
    assert {r['star'] for r in context['reviews']} == {1, 5}
    assert len(json.dumps(context, ensure_ascii=False)) < 190000
    assert '评论样本' in make_report(CONFIG, result, draft())['html']


def test_context_excludes_superseded_and_failed_sources():
    result = fixture()
    result['calls'][0]['key'] = 'same'
    newer = copy.deepcopy(result['calls'][0]); newer['id'] = 'C005'
    failed = copy.deepcopy(newer); failed.update(id='C006', status='failed')
    result['calls'].extend([newer, failed])
    context = report_context(result, CONFIG, None, lambda: None)
    ids = {source['id'] for source in context['sources']}
    assert 'C005' in ids and 'C001' not in ids and 'C006' not in ids


def test_existing_checkpoint_findings_reused_without_model_or_invalid_refs():
    import hashlib
    import json
    from app.joint_report_context import legacy_notes
    call = {'id': 'C001', 'response': {'title': 'Tent'}}
    batch = [{'ref': 'C001#/title', 'value': 'Tent'}]
    key = hashlib.sha256(json.dumps([CONFIG, batch], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    notes, count = legacy_notes(CONFIG, [call], {key: [
        {'text': 'Saved finding', 'refs': ['C001#/title']},
        {'text': 'Invalid finding', 'refs': ['C001#/invented']}]}, lambda ref: 'Tent')
    assert count == 1 and notes == [{'text': 'Saved finding', 'refs': ['C001#/title']}]


def test_repair_does_not_resend_large_provider_arrays():
    import json
    from app.joint_research import report_repair_payload
    result = fixture()
    result['calls'][0]['response']['irrelevant'] = ['x'*2000]*1000
    payload = report_repair_payload(CONFIG, result,
        {'sections': [{'body': 'fix', 'refs': ['C001#/items/0/asin']}]},
        [{'path': 'report.sections[0].refs[0]'}])
    assert len(json.dumps(payload, ensure_ascii=False)) < 5000
    assert payload['evidence'][0]['fields'][0]['value'] == ASIN
