"""Stop only the explicitly requested report, preserving every saved checkpoint."""
import json
import os
import sys
from sqlalchemy import text
from sqlalchemy.orm import Session

sys.path.insert(0, sys.argv[1])
from app.database import database_url, make_engine
from app.market_insights import MarketQuery, now

TARGET = 'af63d5e6-b2a1-4c24-b7c5-f37e2a8ae1a4'
engine = make_engine(database_url())
try:
    with Session(engine) as session, session.begin():
        row = session.get(MarketQuery, TARGET, with_for_update=True)
        result = json.loads(row.result or '{}') if row else {}
        if not row or row.section != 'joint-research' or result.get('phase') != 'report':
            raise RuntimeError('Requested report identity or phase changed; nothing stopped.')
        for table in ('image_jobs', 'agent_runs', 'creation_executions', 'market_queries',
                      'keyword_pages', 'keyword_trends', 'category_studies', 'monitor_runs', 'monitor_discoveries'):
            if table in ('monitor_runs', 'monitor_discoveries') and os.environ.get('SKILL_FORGE_MONITOR_EXTERNAL_WORKER') == '1':
                continue  # Runs in the separate desktop worker, which stays running.
            exclusion = ' AND id <> :target' if table == 'market_queries' else ''
            count = session.scalar(text('SELECT count(*) FROM '+table+
                " WHERE status IN ('queued','running','waiting_for_verification')"+exclusion), {'target': TARGET})
            if count: raise RuntimeError('Other business tasks active; refusing API interruption: '+table)
        if any(c.get('status') in ('pending', 'unknown') for c in result.get('calls', [])):
            raise RuntimeError('Source charge pending; preserve its uncertainty before interruption.')
        if row.status not in ('running', 'partial'):
            raise RuntimeError('Report status changed; nothing stopped.')
        result['report_interruption'] = {'at': now(), 'reason': '用户要求停止耗时报告并调查',
                                         'saved_batches': len(result.get('report_evidence_notes', {}))}
        row.result = json.dumps(result, ensure_ascii=False)
        row.status, row.active_key, row.updated_at = 'partial', None, now()
        row.error = '用户已暂停报告；已保存证据和分批分析，不会自动续跑。已提交的模型请求费用需以服务商记录为准。'
        print(json.dumps({'target': TARGET, 'status': row.status,
                          'saved_batches': len(result.get('report_evidence_notes', {}))}))
finally:
    engine.dispose()
