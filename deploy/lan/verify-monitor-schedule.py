"""Read-only release verification; no scheduling, browser or paid API actions."""
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import database_url, make_engine
from app.competitor_monitor_models import MonitorTarget
from app.competitor_monitor import schedule_readiness

engine = make_engine(database_url())
try:
    with Session(engine) as session:
        results = [schedule_readiness(session, target) for target in session.scalars(
            select(MonitorTarget).where(MonitorTarget.archived.is_(False)))]
        assert all(isinstance(result['allowed'], bool) and result['reason'] for result in results)
        assert all(result['verified'] for result in results if result['allowed'])
        print(json.dumps({'checked': len(results), 'eligible': sum(result['allowed'] for result in results),
            'blocked': sum(not result['allowed'] for result in results), 'status': 'ready'}))
finally:
    engine.dispose()
