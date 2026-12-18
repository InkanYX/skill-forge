"""Offline safeguards for lean collection, phase routing and draft continuation."""
import copy
import json

import pytest
from sqlalchemy.orm import Session

from app.joint_collection_context import collection_context, compact_index, compact_requirements
from app.joint_report_data import evidence_index, requirements
from app.joint_research import evidence_ref, process_joint, report_fingerprint, skill_bundle
from app.market_insights import MarketQuery
from test_joint_report_data import fixture
from test_joint_report_recovery import report_job
from test_joint_research import ASIN, CONFIG, PARENT, Seller, Xiyou, db, read, report_draft


def write_result(engine, identifier, result):
    with Session(engine) as session:
        row = session.get(MarketQuery, identifier)
        row.result = json.dumps(result)
        session.commit()


def test_planner_omits_review_bodies_and_numeric_arrays_but_keeps_query_and_cursor():
    result = fixture()
    call = result['calls'][0]
    call['arguments']['page'] = {'cursor': 0, 'size': 100}
    call['response']['page'] = {'hasMore': True, 'nextCursor': {'offset': 100}, 'total': 250}
    call['response']['unused'] = ['raw-content-never-send'*1000]*100
    before = copy.deepcopy(result)
    context = collection_context(result, CONFIG, 'enrichment')
    assert len(json.dumps(context)) < 5000
    assert 'raw-content-never-send' not in json.dumps(context)
    assert context['query_history'][0]['arguments']['page'] == {'cursor': 0, 'size': 100}
    assert context['query_history'][0]['pagination'][0]['nextCursor'] == {'offset': 100}
    assert result == before


def test_discovery_projects_real_candidate_refs_and_prefers_complete_nested_product():
    result = fixture()
    result['calls'][0]['response']['asin'] = ASIN
    result['calls'][0]['response']['items'][0].update(title='Storage Tent', price=79.99)
    context = collection_context(result, CONFIG, 'discovery')
    fields = next(item['fields'] for item in context['candidate_facts'] if item.get('fields', {}).get('title'))
    assert fields['title']['value'] == 'Storage Tent'
    for item in fields.values():
        assert evidence_ref(result['calls'], item['ref']) == item['value']


def test_discovery_retains_actionable_related_keywords_without_full_raw_response():
    result = fixture()
    result['calls'].append({'id': 'C005', 'tool': 'keyword_related_list', 'status': 'succeeded',
        'provider': 'sellersprite', 'arguments': {'keyword': 'bike tent'}, 'response': {
            'items': [{'keyword': 'outdoor bike shelter', 'searchVolume': 1200,
                       'irrelevant': 'unused text'*1000}]}})
    context = collection_context(result, CONFIG, 'discovery')
    word = next(item['keyword'] for item in context['candidate_facts'] if 'keyword' in item)
    assert evidence_ref(result['calls'], word['keyword']['ref']) == 'outdoor bike shelter'
    assert word['searchVolume']['value'] == 1200
    assert 'unused text' not in json.dumps(context)


def test_superseded_and_failed_product_facts_are_not_reintroduced():
    result = fixture()
    first = result['calls'][0]
    first['key'] = 'product'
    newer = copy.deepcopy(first)
    newer.update(id='C005')
    newer['response']['items'][0]['brand'] = 'New'
    failed = copy.deepcopy(newer)
    failed.update(id='C006', status='failed')
    result['calls'].extend([newer, failed])
    context = collection_context(result, CONFIG, 'discovery')
    assert context['query_history'][0]['superseded_by'] == 'C005'
    assert len(context['query_history']) == 6
    refs = json.dumps(context['candidate_facts'])
    assert 'C005#' in refs and 'C001#' not in refs and 'C006#' not in refs


def test_compact_index_preserves_coverage_without_all_numeric_refs():
    result = fixture()
    index = evidence_index(CONFIG, result)
    compact = compact_index(index)
    assert compact['identities'][ASIN]['parent'] == PARENT
    assert compact['monthly_coverage'][0]['months'] == ['2025-12', '2026-01']
    assert 'C002#/series/parentSales' not in json.dumps(compact)
    checklist = requirements(CONFIG, result, index)
    checklist[0]['missing'] = [f'missing-{i}' for i in range(100)]
    summary = compact_requirements(checklist)[0]
    assert summary['missing_count'] == 100 and len(summary['missing']) == 12
    assert summary['missing_truncated'] is True
    assert len(checklist[0]['missing']) == 100


def test_phase_skills_use_original_sections_and_preserve_source_version():
    full = skill_bundle()
    phases = {phase: skill_bundle(phase) for phase in ('discovery', 'enrichment', 'report', 'repair')}
    assert all(bundle['sha256'] == full['sha256'] for bundle in phases.values())
    assert len(phases['report']['instructions']) < len(full['instructions']) / 3
    assert len(phases['repair']['instructions']) < len(phases['report']['instructions'])
    assert 'curl -sS' not in phases['report']['instructions']
    assert 'reference/tools_index.md' not in phases['report']['loaded_files']
    assert '固定执行模板' in phases['report']['instructions']
    assert '字段映射与刻度陷阱' in phases['repair']['instructions']
    assert '按ASIN和星级轮选' in phases['report']['instructions']
    assert phases['report']['instruction_sha256'] != phases['repair']['instruction_sha256']


def test_missing_stage_section_fails_explicitly_and_code_headings_are_ignored():
    from app.joint_research_skills import sections
    text = '```md\n## fake\n```\n## real\ncontent\n### child\nmore\n## next\nend\n'
    selected, names = sections(text, ['real'])
    assert names == ['real'] and 'more' in selected and 'end' not in selected
    with pytest.raises(ValueError, match='fake'):
        sections(text, ['fake'])


@pytest.mark.parametrize('field', ['calls', 'selected_asins', 'candidates', 'usage', 'unavailable_data', 'report_nonce'])
def test_data_scope_and_explicit_rewrite_invalidate_draft_signature(field):
    result = fixture()
    bundle = skill_bundle('report')
    signature = report_fingerprint(CONFIG, result, bundle)
    modified = copy.deepcopy(result)
    if field == 'calls':
        modified['calls'][0]['response']['items'][0]['brand'] = 'Changed'
    else:
        modified[field] = ['changed'] if field in ('selected_asins', 'candidates') else 'changed'
    assert report_fingerprint(CONFIG, modified, bundle) != signature
    assert report_fingerprint({**CONFIG, 'questions': 'different purpose'}, result, bundle) != signature
    assert report_fingerprint(CONFIG, result, {**bundle, 'instruction_sha256': 'updated'}) != signature


def test_retry_repairs_saved_draft_without_rewriting_or_recollecting(db):
    identifier = report_job(db)
    bad = copy.deepcopy(report_draft())
    bad['charts'] = []
    bad['products'][0]['fields']['price'] = 'C001#/missing_price'
    first_calls = []
    def interrupted(system, payload):
        first_calls.append(payload)
        if len(first_calls) == 2:
            raise RuntimeError('interrupted before repair returned')
        return copy.deepcopy(bad)
    process_joint(db, identifier, model=interrupted)
    assert read(db, identifier)[0] == 'partial'
    calls = []
    def repair(system, payload):
        calls.append(payload)
        assert 'validation_errors' in payload and 'evidence' in payload
        assert 'output_contract' not in payload
        assert 'reference/tools_index.md' not in system
        return {'patches': [{'path': 'report.products[0].fields.price',
                             'value': 'C001#/data/items/0/price'}]}
    process_joint(db, identifier, model=repair)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(calls) == 1 and len(Seller.calls) == 1 and not Xiyou.calls
    assert result['report_timing']['draft_reused'] is True
    assert result['report_timing']['analysis_model_calls'] == 0
    assert result['report_timing']['repair_model_calls'] == 1
    assert any(a['kind'] == 'cached_validation' for a in result['report_attempts'])


def test_retry_valid_saved_draft_does_not_call_model(db):
    identifier = report_job(db)
    result = read(db, identifier)[1]
    good = report_draft(); good['charts'] = []
    result['report_attempts'] = [{'status': 'validating', 'draft': good,
        'input_fingerprint': report_fingerprint(CONFIG, result, skill_bundle('report'))}]
    write_result(db, identifier, result)
    def forbidden(*args):
        raise AssertionError('unchanged saved draft must be validated locally')
    process_joint(db, identifier, model=forbidden)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert result['report_attempts'][-1]['kind'] == 'cached_validation'
    assert result['report_attempts'][-1]['model_seconds'] == 0


def test_untagged_legacy_draft_is_not_blindly_reused(db):
    identifier = report_job(db)
    result = read(db, identifier)[1]
    result['report_attempts'] = [{'status': 'failed', 'draft': {'summary': 'old unverified draft'}}]
    write_result(db, identifier, result)
    calls = []
    good = report_draft(); good['charts'] = []
    process_joint(db, identifier, model=lambda *args: calls.append(args) or good)
    assert read(db, identifier)[0] == 'succeeded' and len(calls) == 1


def test_unchanged_complete_report_reused_without_duplicate_version(db):
    identifier = report_job(db)
    good = report_draft(); good['charts'] = []
    process_joint(db, identifier, model=lambda *_: good)
    result = read(db, identifier)[1]
    result['phase'] = 'report'
    write_result(db, identifier, result)
    def forbidden(*args):
        raise AssertionError('complete report already exists')
    process_joint(db, identifier, model=forbidden)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(result['versions']) == 1 and result['report_reuse']['version'] == 1


def test_changed_evidence_generates_new_draft_and_preserves_old_version(db):
    identifier = report_job(db)
    good = report_draft(); good['charts'] = []
    process_joint(db, identifier, model=lambda *_: good)
    result = read(db, identifier)[1]
    old = copy.deepcopy(result['versions'][0])
    result['calls'][0]['response']['data']['items'][0]['brand'] = 'Updated'
    result['phase'] = 'report'
    write_result(db, identifier, result)
    calls = []
    process_joint(db, identifier, model=lambda *args: calls.append(args) or good)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(calls) == 1 and result['report_timing']['draft_reused'] is False
    assert result['versions'][0] == old and len(result['versions']) == 2


def test_interrupted_explicit_rewrite_resumes_new_draft_instead_of_older_report(db):
    identifier = report_job(db)
    good = copy.deepcopy(report_draft()); good['charts'] = []
    process_joint(db, identifier, model=lambda *_: good)
    result = read(db, identifier)[1]
    result.update(phase='report', report_force_rewrite=True, report_nonce='explicit-new-version')
    write_result(db, identifier, result)
    bad = copy.deepcopy(good)
    bad['products'][0]['fields']['price'] = 'C001#/missing_price'
    calls = []
    def interrupted(*args):
        calls.append(args)
        if len(calls) > 1:
            raise RuntimeError('repair interrupted')
        return bad
    process_joint(db, identifier, model=interrupted)
    assert read(db, identifier)[0] == 'partial'
    repairs = []
    process_joint(db, identifier, model=lambda system, payload: repairs.append(payload) or {
        'patches': [{'path': 'report.products[0].fields.price', 'value': 'C001#/data/items/0/price'}]})
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(result['versions']) == 2 and len(repairs) == 1
    assert 'validation_errors' in repairs[0]


def test_compiler_change_reuses_analysis_and_rebuilds_report_locally(db, monkeypatch):
    identifier = report_job(db)
    good = copy.deepcopy(report_draft()); good['charts'] = []
    process_joint(db, identifier, model=lambda *_: good)
    result = read(db, identifier)[1]
    result['phase'] = 'report'
    write_result(db, identifier, result)
    monkeypatch.setattr('app.joint_research.report_renderer_fingerprint', lambda: 'fixed-compiler')
    def forbidden(*args):
        raise AssertionError('renderer fix should not rewrite analysis')
    process_joint(db, identifier, model=forbidden)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(result['versions']) == 2
    assert result['versions'][-1]['renderer_fingerprint'] == 'fixed-compiler'
    assert result['report_timing']['analysis_model_calls'] == 0
