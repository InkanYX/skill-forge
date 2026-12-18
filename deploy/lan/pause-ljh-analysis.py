"""Pause one explicitly authorized analysis after its API worker has stopped."""
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('backend')
parser.add_argument('--pause', action='store_true')
args = parser.parse_args()
sys.path.insert(0, args.backend)
from sqlalchemy import select, func, inspect, update
from sqlalchemy.orm import Session
from app.database import (make_engine, database_url, UserAccount, CreationExecution,
                          CreationProject, ImageJob, AgentRun)
from app.image_jobs import now

TARGET = '74a1369b-86a8-4388-951e-8a767db5ac7a'
engine = make_engine(database_url())
try:
    with Session(engine) as session, session.begin():
        task = session.get(CreationExecution, TARGET, with_for_update=args.pause)
        project = session.get(CreationProject, task.project_id) if task else None
        user = session.get(UserAccount, project.owner_id) if project else None
        if not task or task.stage != 'analysis' or not user or 'ljh' not in (user.username.lower(), user.display_name.lower()):
            raise RuntimeError('Authorized analysis identity did not match.')
        tables = [(ImageJob, None), (AgentRun, None), (CreationExecution, TARGET)]
        from app.market_insights import MarketQuery
        from app.keyword_rankings import KeywordPage
        from app.keyword_trends import KeywordTrend
        from app.category_research import CategoryStudy
        from app.competitor_monitor_models import MonitorRun, MonitorDiscovery
        tables += [(m, None) for m in (MarketQuery, KeywordPage, KeywordTrend, CategoryStudy, MonitorRun, MonitorDiscovery)
                   if inspect(engine).has_table(m.__tablename__)]
        counts = {}
        for model, excluded in tables:
            query = select(func.count()).select_from(model).where(model.status.in_(('queued', 'running', 'waiting_for_verification')))
            if excluded: query = query.where(model.id != excluded)
            counts[model.__tablename__] = session.scalar(query)
        if any(counts.values()):
            for active, parent, owner in session.execute(select(CreationExecution, CreationProject, UserAccount)
                    .join(CreationProject, CreationExecution.project_id == CreationProject.id)
                    .join(UserAccount, CreationProject.owner_id == UserAccount.id)
                    .where(CreationExecution.status.in_(('queued', 'running')))):
                print(json.dumps({'active_id': active.id, 'stage': active.stage, 'account': owner.display_name,
                                  'status': active.status, 'created': active.created_at}, ensure_ascii=True))
            raise RuntimeError('Other business tasks active; refusing interruption: ' + json.dumps(counts))
        result = {'target': TARGET, 'status_before': task.status, 'other_active': counts, 'paused': False}
        if args.pause and task.status in ('queued', 'running'):
            stamp = now()
            message = '用户要求暂停分析以更新服务；已保留读取记录和已完成阶段，未自动重试。'
            data = json.loads(project.content)
            checkpoint = data.get('analysis_checkpoint')
            if checkpoint and checkpoint.get('execution_id') == TARGET:
                checkpoint.update(status='failed', error=message, updated_at=stamp)
            output = json.loads(task.output or '{}')
            if 'analysis_progress' in output:
                output['analysis_progress'].update(status='failed', error=message, updated_at=stamp, can_resume=True)
            # Core updates avoid unrelated team publication side effects on pause.
            session.execute(update(CreationExecution).where(CreationExecution.id == TARGET).values(
                status='failed', error=message, updated_at=stamp, lease_until=None,
                output=json.dumps(output, ensure_ascii=False)))
            session.execute(update(CreationProject).where(CreationProject.id == project.id).values(
                content=json.dumps(data, ensure_ascii=False), revision=project.revision + 1, updated_at=stamp))
            result['paused'] = True
        print(json.dumps(result))
finally:
    engine.dispose()
