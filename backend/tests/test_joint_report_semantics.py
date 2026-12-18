"""Regression coverage for the saved report's two false positives."""
import copy

import pytest

from app.joint_report_layout import evidence_cell
from app.joint_report_validation import ReportValidationError
from app.joint_research import process_joint
from app.joint_research_report import make_report
from test_joint_report_formats import chart_fixture
from test_joint_report_recovery import report_job
from test_joint_research import CONFIG, Seller, Xiyou, db, read, report_draft


def growth_fixture(value):
    result, draft = chart_fixture(value=value)
    record = result['calls'][1]['response']['data']['series'][0]
    record['totalTrafficGrowthRate'] = record.pop('value')
    ref = 'C002#/data/series/0/totalTrafficGrowthRate'
    draft['charts'][0]['unit'] = '%'
    draft['charts'][0]['series'][0]['points'][0].update(ref=ref, scale=100)
    draft['tables'] = [{'columns': [{'key': 'change', 'label': '增长率'}],
                        'rows': [{'cells': {'change': {'ref': ref, 'unit': '%', 'scale': 100}}}]}]
    return result, draft


@pytest.mark.parametrize('value', [1.19779, 15, -1, -0.1, 0, None])
def test_growth_conversion_matches_tables_and_charts(value):
    result, draft = growth_fixture(value)
    original = copy.deepcopy(draft)
    report = make_report(CONFIG, result, draft)
    expected = None if value is None else value * 100
    assert report['charts'][0]['series'][0]['points'][0]['value'] == expected
    assert report['tables'][0]['rows'][0]['change']['value'] == expected
    assert draft == original


@pytest.mark.parametrize('value', ['119.779%', True, float('inf'), -1.2])
def test_growth_conversion_still_rejects_invalid_or_already_percent_values(value):
    result, draft = growth_fixture(value)
    with pytest.raises(ReportValidationError) as exc:
        make_report(CONFIG, result, draft)
    assert len(exc.value.issues) == 2  # chart and table, in a single repair payload


def test_unknown_ratio_and_share_do_not_inherit_growth_exception():
    result, draft = chart_fixture(value=1.19779)
    for field in ('value', 'organicTrafficShare', 'exchangeRate', 'growthPercent'):
        result['calls'][1]['response']['data']['series'][0][field] = 1.19779
        ref = f'C002#/data/series/0/{field}'
        with pytest.raises(ReportValidationError):
            evidence_cell(result['calls'], {'ref': ref, 'unit': '%', 'scale': 100})


@pytest.mark.parametrize('text', [
    '近7日自然与广告流量结构', '过去30天流量结构', '2026年11月研究期',
    '2026-01至2026-11的趋势', 'last 7 days traffic mix',
])
def test_cited_time_labels_are_accepted(text):
    result, _ = chart_fixture()
    cell = evidence_cell(result['calls'], {'text': text, 'refs': ['C002#/data/series']})
    assert cell['value'] == text


@pytest.mark.parametrize('text', ['月销999', '近7日增长119.779%', '2026年11月售出100件'])
def test_time_labels_do_not_hide_unbound_measurements(text):
    result, _ = chart_fixture()
    with pytest.raises(ReportValidationError):
        evidence_cell(result['calls'], {'text': text, 'refs': ['C002#/data/series']})


def test_combined_brand_and_asin_labels_must_match_cited_metadata():
    result, _ = chart_fixture()
    source = result['calls'][1]['response']['data']
    source.update(brand='Brand24', asin='B0CM5NRXLZ')
    refs = ['C002#/data/brand', 'C002#/data/asin']
    cell = {'text': 'Brand24／B0CM5NRXLZ', 'refs': refs}
    assert evidence_cell(result['calls'], cell)['value'] == cell['text']
    for text in ('Brand24／B0CM5NRXL1', 'Brand24／B0CM5NRXLZ 月销999'):
        with pytest.raises(ReportValidationError):
            evidence_cell(result['calls'], {**cell, 'text': text})


def test_semantic_errors_across_chart_table_and_metadata_are_collected_together():
    result, draft = growth_fixture(1.19779)
    draft['charts'][0]['series'][0]['points'][0]['scale'] = True
    draft['tables'][0]['rows'] *= 2
    for row in draft['tables'][0]['rows']:
        row['cells']['change'] = {'text': '月销999', 'refs': ['C002#/data/series']}
    draft['highlights'] = [{'ref': 'C002#/data/series/0/totalTrafficGrowthRate'}]
    draft['scorecard'] = [{'dimension': '竞争强度', 'score': 11, 'refs': []}]
    with pytest.raises(ReportValidationError) as exc:
        make_report(CONFIG, result, draft)
    paths = [issue['path'] for issue in exc.value.issues]
    assert len(paths) == 5
    assert any('charts[0]' in path for path in paths)
    assert sum('tables[0]' in path for path in paths) == 2
    assert 'report.highlights[0]' in paths
    assert 'report.scorecard[0].score' in paths


def test_one_model_repair_receives_all_semantic_errors_without_more_source_calls(db):
    identifier = report_job(db)
    good = copy.deepcopy(report_draft())
    good['charts'] = []
    bad = copy.deepcopy(good)
    bad['tables'] = [{'columns': [{'key': 'sales', 'label': '销量'}], 'rows': [
        {'cells': {'sales': {'text': '月销999', 'refs': ['C001#/data/items/0']}}},
        {'cells': {'sales': {'text': '月销888', 'refs': ['C001#/data/items/0']}}},
    ]}]
    payloads = []
    def model(system, payload):
        payloads.append(payload)
        return bad if len(payloads) == 1 else {'patches': [
            {'path': issue['path'], 'value': {'ref': 'C001#/data/items/0/price'}}
            for issue in payload['validation_errors']]}
    process_joint(db, identifier, model=model)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(payloads) == 2
    assert len(payloads[1]['validation_errors']) == 2
    assert len(Seller.calls) == 1 and not Xiyou.calls
    assert len(result['report_attempts']) == 2
