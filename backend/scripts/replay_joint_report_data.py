"""Compile a saved collection locally, with zero model/MCP calls or DB writes."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.joint_research_report import make_report

parser = argparse.ArgumentParser()
parser.add_argument('saved_result')
parser.add_argument('output')
args = parser.parse_args()
result = json.loads(Path(args.saved_result).read_text(encoding='utf-8'))
config = result['versions'][-1]['config']
report = make_report(config, result, result['report_attempts'][-1]['draft'])
destination = Path(args.output)
destination.mkdir(parents=True, exist_ok=True)
for name, value in (('market_report.html', report['html']), ('market_report.md', report['markdown']),
                    ('research_data.json', json.dumps({'config': config, 'calls': result['calls'], 'report': {k: v for k, v in report.items() if k not in ('html', 'markdown')}}, ensure_ascii=False))):
    (destination / name).write_text(value, encoding='utf-8')
print(json.dumps({'model_calls': 0, 'mcp_calls': 0, 'database_writes': 0,
    'tables': {t['slot']: len(t['rows']) for t in report['template_tables']},
    'missing': {r['slot']: len(r['missing']) for r in report['data_requirements'] if not r['complete']}}, ensure_ascii=False))
