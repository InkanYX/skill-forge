import pytest

from app.joint_research_report import make_report
from app.joint_report_validation import ReportValidationError
from app.joint_market_data import category_node, proposals, evidence
from test_joint_keyword_collection import call
from test_joint_report_data import fixture, draft
from test_joint_research import CONFIG


def test_natural_language_scope_queries_complete_carports_leaf_not_sample():
    result = fixture()
    config = {**CONFIG, 'topic': 'metal carport', 'category': 'carports下中的metal carport，排除布顶'}
    identifier = '2972638011:13400641:13638750011'
    call(result, 'category_search', [{'categoryId': identifier,
        'name': 'Patio, Lawn & Garden:Outdoor Storage & Housing:Carports', 'productCount': 1849},
        {'categoryId': '1:2:3', 'name': 'Tools:Metal Detectors', 'productCount': 999}], {'marketplace': 'US'})
    assert category_node(config, result)['id'] == identifier
    actions = proposals(config, result)
    assert len(actions) == 2
    assert all(a[1] == 'category_report_detail' and a[2]['categoryId'] == identifier for a in actions)
    assert all('asins' not in a[2] for a in actions)
    assert '此前未执行' in evidence(config, result)['missing_reason']
    assert evidence(config, result)['recent'] is None  # no invented values


def test_excluded_or_ambiguous_category_is_not_guessed():
    for category in ('metal carport，排除Carports', 'Carports or Storage Sheds'):
        result = fixture()
        call(result, 'category_search', [{'categoryId': '1:2:3', 'name': 'Patio:Carports', 'productCount': 1},
            {'categoryId': '1:2:4', 'name': 'Patio:Storage Sheds', 'productCount': 1}], {'marketplace': 'US'})
        assert category_node({**CONFIG, 'category': category}, result) is None


def brief_draft():
    value = draft()
    value['sections'][0].update(chapter='decision', brief={'conclusion': '适合小批量验证。',
        'evidence': '需求有季节差异。', 'action': '优先验证安装体验。', 'caveat': '样本不代表全部市场。'},
        body='补充说明保留。')
    return value


def test_structured_insights_display_and_full_text_is_preserved_in_details():
    report = make_report(CONFIG, fixture(), brief_draft())
    for field in ('conclusion', 'evidence', 'action', 'caveat'):
        assert f'data-insight="{field}"' in report['html']
    assert '<summary>展开完整分析与口径</summary><p>补充说明保留。</p>' in report['html']
    assert '建议行动：优先验证安装体验。' in report['markdown']
    assert report['sections'][0]['refs'] == ['C001#/items/0']


def test_legacy_analysis_is_lossless_but_process_text_not_featured():
    value = draft()
    value['sections'][0]['chapter'] = 'decision'
    value['sections'][0]['body'] = '我需要先查看资料。产品有实际使用价值。局限是缺少完整市场量。'
    report = make_report(CONFIG, fixture(), value)
    excerpt = report['html'].split('class="insight-excerpt">')[1].split('</p>')[0]
    assert '我需要' not in excerpt and '局限' in excerpt
    assert value['sections'][0]['body'] in report['html']
    assert report['sections'][0]['body'] == value['sections'][0]['body']


@pytest.mark.parametrize('key,value', [('conclusion', '我需要先查看资料'), ('action', 123), ('evidence', '长'*261)])
def test_invalid_brief_uses_existing_precise_repair_path(key, value):
    data = brief_draft()
    data['sections'][0]['brief'][key] = value
    with pytest.raises(ReportValidationError) as exc:
        make_report(CONFIG, fixture(), data)
    assert exc.value.issues[0]['path'] == 'report.sections[0].brief.'+key
