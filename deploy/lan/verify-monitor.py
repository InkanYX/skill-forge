"""Read-only release checks without exposing connection credentials."""
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import cv2
import openpyxl
from sqlalchemy import inspect
from app.database import database_url, make_engine
from app import monitor_worker

engine = make_engine(database_url())
try:
    columns = {c['name']: c for c in inspect(engine).get_columns('monitor_runs')}
    assert columns['status']['type'].length >= len('waiting_for_verification')
    assert inspect(engine).has_table('monitor_mail_preferences')
    assert inspect(engine).has_table('monitor_mail_outbox')
    print('Monitoring dependencies and PostgreSQL verification status column verified.')
finally:
    engine.dispose()
