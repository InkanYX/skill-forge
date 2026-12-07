"""Backfill account defaults after deployment without touching credentials or history."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import ImageConfiguration, database_url, make_engine
from app.task_model_configuration import sync_account_tasks

engine = make_engine(database_url())
try:
    count = 0
    with Session(engine) as session, session.begin():
        for config in session.scalars(select(ImageConfiguration)):
            sync_account_tasks(session, config)
            count += 1
    print(json.dumps({'status': 'synced', 'accounts': count}))
finally:
    engine.dispose()
