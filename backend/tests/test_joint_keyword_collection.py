import copy

from app.joint_enrichment_plan import next_call
from app.joint_keyword_data import (MAX_WORDS, core_words, coverage, keyword_evidence,
                                    proposals, representatives, targets)
from app.joint_report_data import evidence_index, requirements
from app.joint_research_report import make_report
from test_joint_balanced_collection import catalog
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG, ASIN, PARENT


def call(result, tool, rows, args, provider='sellersprite', **extra):
    result['calls'].append(dict(id=f'C{len(result["calls"])+1:03}', provider=provider, tool=tool,
        arguments=args, response={'data': {'list': rows}}, status='succeeded',
        created_at='2026-12-18T08:00:00Z', **extra))
    return result['calls'][-1]


def discovered():
    result = fixture()
    for word in core_words(CONFIG):
        call(result, 'keyword_related_list', [{'keyword': word, 'searchVolume': 1000,
             'ppcBid': .8, 'competition': 123, 'monopolyClickRate': .65, 'month': '202611',
             'relevancy': 99}], {'seedKeyword': word})
    call(result, 'get_asin_keywords', [{'searchTerm': 'Bicycle Shelter',
         'trafficSummary': {'traffic': {'total': 88}}}], {'asin': ASIN}, 'xiyou')
    return result


def test_related_fields_are_reused_and_only_competitor_words_need_seller_batch():
    result = discovered()
    actions = proposals(CONFIG, result, evidence_index(CONFIG, result))
    assert [a[1] for a in actions] == ['keyword_batch_info', 'get_keyword_info']
    assert actions[0][2]['keywords'] == ['bicycle shelter']
    assert set(actions[1][2]['keywords']) == set(core_words(CONFIG)+['bicycle shelter'])


def test_real_xiyou_fields_are_typed_with_original_pointers_and_separate_periods():
    result = discovered()
    call(result, 'get_keyword_info', [{'searchTerm': 'bike tent', 'weeklySearchVolume': 250,
         'costPerClick': 1.2, 'competitiveDifficulty': 73, 'queryPeriod': '2026-12-08~2026-12-14'}],
         {'keywords': ['bike tent']}, 'xiyou')
    report = make_report(CONFIG, result, draft())
    table = next(t for t in report['template_tables'] if t['slot'] == 'keywords')
    row = next(r for r in table['rows'] if r['keyword']['value'] == 'bike tent')
    assert row['searches']['value'] == 1000 and row['searches']['unit'] == '次/月'
    assert row['weekly']['value'] == 250 and row['weekly']['unit'] == '次/周'
    assert row['difficulty']['value'] == 73 and row['competition']['value'] == 123
    assert row['cpc']['value'] == 1.2 and row['click_share']['value'] == 65
    assert row['difficulty']['refs'] == ['C008#/data/list/0/competitiveDifficulty']
    assert '202611' in row['period']['value'] and '2026-12-08~2026-12-14' in row['period']['value']
    assert '周搜索量' in report['html'] and '竞争商品数' in report['html']


def test_product_count_is_never_difficulty_and_search_only_is_partial():
    result = discovered()
    status = next(r for r in requirements(CONFIG, result) if r['slot'] == 'keywords')
    assert not status['complete'] and 'bike tent:竞争难度' in status['missing']
    assert 'bicycle shelter:搜索量' in status['missing']
    row = next(r for r in keyword_evidence(result) if r['keyword'] == 'bike tent')
    assert 'difficulty' not in row['values']


def test_batches_continue_past_first_twenty_and_empty_metrics_do_not_repeat():
    result = discovered()
    # No metrics: forces two seller batches; discovery pool still has an explicit bound.
    call(result, 'keyword_related_list', [{'keyword': f'related {i}', 'relevancy': 100-i}
         for i in range(100)], {'seedKeyword': 'bike tent'})
    index = evidence_index(CONFIG, result)
    assert len(targets(CONFIG, index['keyword_evidence'])) == MAX_WORDS
    batches = []
    for _ in range(4):
        actions = [a for a in proposals(CONFIG, result, evidence_index(CONFIG, result)) if a[1] == 'keyword_batch_info']
        if not actions:
            break
        _, tool, args = actions[0]
        batches.append(args['keywords'])
        call(result, tool, [{'keyword': w, 'status': 'no_data'} for w in args['keywords']], args)
    assert len(batches) == 2 and all(len(b) <= 20 for b in batches)
    assert not set(batches[0]) & set(batches[1])
    assert not any(a[1] == 'keyword_related_list' for a in proposals(CONFIG, result, evidence_index(CONFIG, result)))


def test_attempted_failure_or_uncertain_batch_is_not_automatically_resubmitted():
    for state in ('failed', 'pending', 'unknown'):
        result = discovered()
        entry = call(result, 'keyword_batch_info', [], {'keywords': ['bicycle shelter']})
        entry['status'] = state
        assert not any(a[1] == 'keyword_batch_info' for a in proposals(CONFIG, result, evidence_index(CONFIG, result)))


def test_missing_keyword_is_disclosed_to_planner_and_report_without_zero_history():
    from app.joint_collection_context import collection_context
    from app.joint_report_context import build_dossier
    from app.joint_source_status import source_gaps
    result = fixture()
    result['calls'].append({'id': 'C005', 'provider': 'sellersprite', 'tool': 'keyword_trend',
        'status': 'failed', 'arguments': {'marketplace': 'US', 'keyword': 'missing keyword'},
        'response': {'error': {'code': 'NOT_FOUND', 'message': '关键词未被月度统计词库收录'},
                     'billing': {'chargedUnits': 0}}, 'billing': {'chargedUnits': 0}})
    gaps = source_gaps(result)
    assert gaps[0]['error_type'] == 'not_found' and gaps[0]['target'] == 'missing keyword'
    assert collection_context(result, CONFIG, 'enrichment')['source_gaps'] == gaps
    assert build_dossier(result, CONFIG)['source_gaps'] == gaps
    report = make_report(CONFIG, result, draft())
    assert any('missing keyword' in note and '未收录' in note for note in report['limitations'])
    history = next(r for r in report['coverage_summary'] if r['slot'] == 'keyword_history')
    assert 'missing keyword' in history['reason']
    assert 'missing keyword' not in evidence_index(CONFIG, result)['keywords']
    assert all('C005#' not in str(chart) for chart in report['charts'])


def test_refresh_allows_new_discovery_and_no_data_attempts_without_infinite_retry():
    result = discovered()
    call(result, 'keyword_batch_info', [], {'keywords': ['bicycle shelter']})
    result['collection_round'] = 1
    actions = proposals(CONFIG, result, evidence_index(CONFIG, result))
    assert [a[1] for a in actions[:3]] == ['keyword_related_list', 'keyword_related_list', 'get_asin_keywords']
    assert next(a for a in actions if a[1] == 'keyword_batch_info')[2]['keywords'] == ['bicycle shelter']


def test_latest_success_replaces_old_metrics_but_failed_response_is_not_evidence():
    result = discovered()
    result['calls'][4]['key'] = 'same'
    newer = copy.deepcopy(result['calls'][4])
    newer.update(id='NEW', response={'data': {'list': [{'keyword': 'bike tent', 'searchVolume': 9}]}})
    result['calls'].append(newer)
    rows = [r for r in keyword_evidence(result) if r['keyword'] == 'bike tent']
    assert len(rows) == 1 and rows[0]['values']['searches']['value'] == 9
    newer['response']['success'] = False
    assert not any(r['keyword'] == 'bike tent' for r in keyword_evidence(result))


def test_unknown_dates_stay_unknown_and_no_data_is_not_zero():
    result = fixture()
    call(result, 'keyword_batch_info', [{'keyword': 'bike tent', 'searchVolume': 0, 'ppcBid': None}],
         {'keywords': ['bike tent']})
    row = keyword_evidence(result)[0]
    assert row['values']['searches']['value'] == 0 and 'cpc' not in row['values']
    assert '来源未提供统计日期' in row['period'] and '采集 2026-12-18' in row['period']
    result['calls'][-1]['response']['data']['list'][0].update(status='no_data')
    assert not keyword_evidence(result)[0]['values']


def test_model_column_mismatch_cannot_fill_missing_factual_cells():
    result = discovered()
    content = draft()
    content['tables'] = [{'slot': 'keywords', 'chapter': 'traffic', 'columns':
        [{'key': k, 'label': k} for k in ('keyword', 'difficulty')], 'rows': [{'cells': {
            'keyword': {'ref': 'C005#/data/list/0/keyword'},
            'difficulty': {'ref': 'C005#/data/list/0/competition'}}}]}]
    report = make_report(CONFIG, result, content)
    row = next(r for t in report['template_tables'] if t['slot'] == 'keywords'
               for r in t['rows'] if r['keyword']['value'] == 'bike tent')
    assert row['difficulty']['value'] is None and row['competition']['value'] == 123


def test_candidate_dedup_uses_case_and_spaces_and_channels_are_both_retained():
    result = discovered()
    call(result, 'keyword_related_list', [{'keyword': '  BIKE   TENT ', 'searchVolume': 99},
         *[{'keyword': f'pool {i}', 'relevancy': 100-i} for i in range(100)]], {'seedKeyword': 'bike tent'})
    words = targets(CONFIG, keyword_evidence(result))
    assert len(words) == MAX_WORDS and words.count('bike tent') == 1
    assert 'bicycle shelter' in words


def test_representative_selection_is_bounded_by_family_and_sample_scope():
    result = fixture()
    result['selected_asins'] += ['B000000002', 'B000000003', 'B000000004', 'B000000005']
    index = evidence_index(CONFIG, result)
    index['identities']['B000000002'] = {'parent': PARENT}
    assert len(representatives(result, index)) == 3
    assert 'B000000002' not in representatives(result, index)
    call(result, 'get_asin_keywords', [{'searchTerm': 'out of sample'}], {'asin': 'B099999999'}, 'xiyou')
    assert not keyword_evidence(result)


def test_empty_discovery_remains_report_gap_but_is_not_retried():
    result = fixture()
    for word in core_words(CONFIG):
        call(result, 'keyword_related_list', [], {'seedKeyword': word})
    call(result, 'get_asin_keywords', [], {'asin': ASIN}, 'xiyou')
    status = coverage(CONFIG, result, evidence_index(CONFIG, result))
    assert any('未返回有效样本' in value for value in status['missing'])
    assert all(a[1] not in ('keyword_related_list', 'get_asin_keywords')
               for a in proposals(CONFIG, result, evidence_index(CONFIG, result)))


def test_live_schema_guard_is_still_used_for_local_keyword_discovery():
    catalogs = catalog()
    catalogs['sellersprite']['keyword_related_list'] = {'inputSchema': {'type': 'object',
        'properties': {k: {} for k in ('marketplace', 'seedKeyword', 'page', 'orderField', 'desc', 'includeFields')},
        'required': ['marketplace', 'seedKeyword'], 'additionalProperties': False}}
    choice = next_call(CONFIG, fixture(), catalogs, evidence_index(CONFIG, fixture()))
    assert choice['call']['tool'] == 'keyword_related_list'
    assert choice['call']['arguments']['seedKeyword'] == 'bike tent'
    assert choice['call']['arguments']['page']['size'] == 100
    catalogs['sellersprite']['keyword_related_list']['inputSchema']['required'].append('unknown_field')
    assert next_call(CONFIG, fixture(), catalogs, evidence_index(CONFIG, fixture()))['call']['tool'] == 'keyword_batch_info'


def test_discovered_keywords_do_not_expand_annual_history_requests():
    result = discovered()
    checklist = {r['slot']: r for r in requirements(CONFIG, result)}
    assert not any('bicycle shelter' in m for m in checklist['keyword_history']['missing'])
    assert 'bicycle shelter' in checklist['keywords']['target_words']
