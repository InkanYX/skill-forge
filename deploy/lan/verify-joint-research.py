"""Offline checks of release wiring; no database writes or provider requests."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from app.joint_research import COLLECTOR, ContinueInput, ResearchConfig, confirmed_asin_scope, candidates_from, skill_bundle
from app.joint_report_validation import ReportEvidenceError, validate_report_references
from app.market_insights import MarketWorker, build_market_router
from app.joint_research_report import make_report, chart_label, chart_number
from app.joint_report_validation import normalize_report_shape

assert COLLECTOR == 'local.joint_market.collect'
assert skill_bundle()
assert 'website-report-profile.md' in skill_bundle()['files']
assert len(list((Path(sys.argv[1]) / 'resources/research-skills').rglob('*.md'))) >= 30
router = build_market_router(None, None)
paths = {r.path for r in router.routes}
assert '/api/market-insights/research/skills' in paths
assert '/api/market-insights/research/{identifier}/artifacts/{filename}' in paths
assert MarketWorker(None, 'release-store').store == 'release-store'
ResearchConfig(title='Offline release check', topic='bike tent', start_month='2025-12', end_month='2026-11')
assert callable(make_report)
assert chart_label({'label_ref': 'C001#/date'}, '2026-01', 'report.charts[0]') == ('2026-01', '2026-01')
assert chart_label({'label': '2026年1月', 'label_ref': 'C001#/date'}, '2026/01', 'report.charts[0]') == ('2026-01', '2026-01')
assert chart_number('1,234.5', '件') == 1234.5
assert normalize_report_shape({'charts': None})['charts'] == []
assert ContinueInput(action='refresh', phase='enrichment', accept_cost=True).phase == 'enrichment'
child, parent = 'B012345678', 'B099999999'
calls = [{'id': 'C001', 'provider': 'sellersprite', 'tool': 'asin_detail', 'status': 'succeeded',
          'response': {'items': [{'asin': child, 'parent': parent}]}}]
assert confirmed_asin_scope({'selected_asins': [child], 'calls': calls}) == {child, parent}
draft = {'products': [{'fields': {'asin': 'C001#/items/0/asin', 'rating': None}}]}
validate_report_references(calls, draft)
assert candidates_from(calls, draft['products'], 10)[0]['asin'] == child
try:
    validate_report_references(calls, {'sections': [{'refs': [None]}]})
    raise AssertionError('Missing citation was accepted.')
except ReportEvidenceError as exc:
    assert exc.issues[0]['path'] == 'report.sections[0].refs[0]'
print('Joint market release verified: resources, routes, evidence diagnostics, source chart labels, nullable groups, number formats, parent scope and refresh actions; paid calls=0.')
