"""Guard a desktop collector restart without interrupting independent API jobs."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.database import database_url, make_engine
from app.category_research import CategoryStudy
from app.competitor_monitor_models import MonitorRun, MonitorDiscovery


engine = make_engine(database_url())
try:
    with Session(engine) as session:
        counts = {
            model.__tablename__: session.scalar(select(func.count()).select_from(model).where(
                model.status.in_(('queued', 'running', 'waiting_for_verification'))))
            for model in (CategoryStudy, MonitorRun, MonitorDiscovery)
        }
    print(json.dumps({'active_desktop_collections': counts}))
    raise SystemExit(1 if any(counts.values()) else 0)
finally:
    engine.dispose()
