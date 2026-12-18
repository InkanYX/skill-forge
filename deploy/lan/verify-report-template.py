"""Check the staged/live template and loaded skill, without external calls."""
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
from app.joint_report_template import PROFILE, TABLES, METRICS, VISUALS
from app.joint_research import REPORT_CONTRACT, skill_bundle, collection_catalogs, selection_issue
from app.joint_report_layout import CHAPTERS, VISIBLE_CHAPTERS, render_html
from app.joint_report_reference_html import CSS
from app.joint_report_data import requirements, evidence_index, comparison_start
from app.joint_report_context import build_dossier
from app.joint_collection_context import collection_context, compact_index
from app.joint_enrichment_plan import next_call
from app.joint_keyword_data import keyword_evidence, proposals as keyword_proposals
from app.joint_market_data import category_node, evidence as market_evidence

assert PROFILE == 'reference-market-report-v3'
assert len(TABLES) == 14 and len(METRICS) == 4 and len(VISUALS) == 3 and len(CHAPTERS) == 10
assert len(VISIBLE_CHAPTERS) == 8
assert PROFILE in REPORT_CONTRACT and PROFILE in skill_bundle()['instructions']
assert all(spec[0] in REPORT_CONTRACT for spec in TABLES)
assert '#0a1220' in CSS and callable(render_html)
assert Path(__import__('app.joint_report_template', fromlist=['x']).__file__).resolve().is_relative_to(root)
assert Path(__import__('app.joint_report_data', fromlist=['x']).__file__).resolve().is_relative_to(root)
assert Path(__import__('app.joint_report_context', fromlist=['x']).__file__).resolve().is_relative_to(root)
assert Path(__import__('app.joint_collection_context', fromlist=['x']).__file__).resolve().is_relative_to(root)
for phase in ('discovery', 'enrichment', 'report', 'repair'):
    bundle = skill_bundle(phase)
    assert bundle['phase'] == phase and bundle['loaded_sections']
    assert len(bundle['instructions']) < len(skill_bundle()['instructions'])
config = {'topic': 'test', 'keywords': [], 'start_month': '2025-12', 'end_month': '2026-11'}
result = {'selected_asins': ['B012345678'], 'calls': []}
checklist = {r['slot']: r for r in requirements(config, result)}
assert len(checklist) == 12 and not any(r['complete'] for r in checklist.values() if r['slot'] != 'sample_pagination')
assert comparison_start(config) == '2024-12'
assert 'report_requirements' in __import__('inspect').getsource(__import__('app.joint_research', fromlist=['x']).process_joint)
assert '采集与报表的数据契约' in skill_bundle()['instructions']
menu = collection_catalogs({'sellersprite': {'asin_list': {}, 'asin_review_list': {}},
                           'xiyou': {'get_asin_info': {}, 'get_account_credit_quota': {}}}, 'discovery')
assert set(menu['sellersprite']) == {'asin_list'} and set(menu['xiyou']) == {'get_asin_info'}
assert selection_issue({'call': {'provider': 'sellersprite', 'tool': 'asin_review_list'}}, menu)['reason'] == 'unavailable_tool'
assert selection_issue({'call': {'provider': 'sellersprite', 'tool': 'asin_list', 'arguments': {}}}, menu) is None
assert selection_issue({'call': {'provider': 'sellersprite', 'tool': 'asin_list'}}, menu)['reason'] == 'invalid_arguments'
from app.joint_research import ENRICH_CONTRACT
assert '"complete":false,"call"' in ENRICH_CONTRACT and '"complete":true' in ENRICH_CONTRACT
assert 'call格式同发现阶段' not in ENRICH_CONTRACT
assert 'tool_selection_diagnostics' in __import__('inspect').getsource(__import__('app.joint_research', fromlist=['x']).process_joint)
print('Reference report v3, report-driven collection, bounded tool correction and loaded skill verified; external calls=0.')
