"""Verify bounded field repair and compiler-owned data, without paid I/O."""
import copy

import pytest

from app.joint_research import repair_report_fields, report_repair_payload, REPORT_WRITING_CONTRACT
from app.joint_research_report import make_report
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG


def test_patch_preserves_other_chapters_and_does_not_mutate_saved_draft():
    original = {'sections': [{'body': 'keep', 'refs': ['C001#/bad']}, {'body': 'unchanged'}]}
    snapshot = copy.deepcopy(original)
    issues = [{'path': 'report.sections[0].refs[0]'}]
    result = repair_report_fields(original, issues, {'patches': [
        {'path': issues[0]['path'], 'value': 'C001#/items/0/asin'}]})
    assert result['sections'][1] == original['sections'][1]
    assert result['sections'][0]['body'] == 'keep'
    assert original == snapshot


@pytest.mark.parametrize('response', [
    {'sections': []}, {'patches': []}, {'patches': [{'path': 'report.summary', 'value': 'changed'}]},
    {'patches': [{'path': 'report.sections[0].refs[0]', 'value': 'ok'}]*2},
    {'patches': [{'path': 'report.sections[0].refs[0]', 'value': 'ok', 'extra': True}]},
])
def test_repair_rejects_full_rewrites_and_unrelated_or_duplicate_fields(response):
    with pytest.raises(ValueError):
        repair_report_fields({'sections': [{'refs': ['bad']}]},
                             [{'path': 'report.sections[0].refs[0]'}], response)


def test_repair_only_sends_faulty_fragment_and_relevant_sources():
    original = {'sections': [{'body': 'faulty', 'refs': ['C001#/missing']},
                              {'body': 'long unrelated narrative'*10000, 'refs': ['C002#']}]}
    result = fixture()
    issues = [{'path': 'report.sections[0].refs[0]', 'reference': 'C001#/missing'}]
    payload = report_repair_payload(CONFIG, result, original, issues)
    assert len(payload['fragments']) == 1
    assert [s['id'] for s in payload['evidence']] == ['C001']
    assert 'previous_draft' not in payload


def test_compiler_populates_data_without_model_copying_tables_or_metrics():
    result = fixture()
    content = draft()
    for key in ('tables', 'highlights', 'charts', 'products', 'family_panel'): content.pop(key, None)
    report = make_report(CONFIG, result, content)
    tables = {t['slot']: t for t in report['template_tables']}
    assert len(tables) == 14 and len(report['chapters']) == 10
    assert tables['monthly_sales']['rows'][0]['sales']['value'] == 100
    assert len(tables['sources']['rows']) == len(result['calls'])
    assert len(report['template_metrics']) == 4 and len(report['template_overview']) == 3
    assert '不要重复输出products' in REPORT_WRITING_CONTRACT


def test_legacy_source_table_cannot_trigger_scalar_citation_repair():
    result = fixture()
    content = draft()
    content['tables'] = [{'slot': 'sources', 'columns': [{'key': 'file', 'label': '文件'}],
                          'rows': [{'cells': {'file': {'ref': 'C001#'}}}]}]
    report = make_report(CONFIG, result, content)
    sources = next(t for t in report['template_tables'] if t['slot'] == 'sources')
    assert len(sources['rows']) == len(result['calls'])


def test_ignoring_source_table_preserves_following_error_paths():
    from app.joint_report_validation import ReportValidationError
    content = draft()
    content['tables'] = [
        {'slot': 'sources', 'rows': [{'cells': {'file': {'ref': 'C001#'}}}]},
        {'columns': [{'label': 'missing key'}], 'rows': []},
    ]
    with pytest.raises(ReportValidationError) as exc:
        make_report(CONFIG, fixture(), content)
    assert exc.value.issues[0]['path'] == 'report.tables[1].columns[0].key'
