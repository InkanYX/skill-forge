import importlib.util
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import ImageJob, UserAccount
from app.standard_image_worker import process_standard_one
from test_image_retry import project_setup, submitted, fail, retry, executor
from test_standard_images import standard


def test_operator_retries_latest_failures_once_and_can_resume(project_setup, monkeypatch, tmp_path):
    client, store, engine, directory, _ = project_setup
    source = submitted(project_setup)
    assert process_standard_one(store, fail)
    assert process_standard_one(store, fail)
    previous = retry(client, source['images'][0]['id']).json()
    assert process_standard_one(store, fail)
    with Session(engine) as session, session.begin():
        job = session.get(ImageJob, previous['id'])
        username = 'retry-test-user'
        session.add(UserAccount(id=job.owner_id, username=username, display_name='Retry Test',
            password_hash='unused', created_at='2026-12-04'))
    path = Path(__file__).resolve().parents[2] / 'deploy/lan/retry-account-images.py'
    spec = importlib.util.spec_from_file_location('operator_image_retry', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report_path = tmp_path / 'report.json'
    monkeypatch.setattr(module.sys, 'argv', [str(path), username, str(uuid4()), str(report_path)])
    monkeypatch.setenv('SKILL_FORGE_DATA_DIR', str(directory))
    monkeypatch.setattr(module, 'database_url', lambda: str(engine.url))
    monkeypatch.setattr(module, 'make_engine', lambda _: engine)
    def finish(_):
        while process_standard_one(store, executor):
            pass
    monkeypatch.setattr(module.time, 'sleep', finish)
    module.main()
    report = json.loads(report_path.read_text())
    assert report['superseded_failed_records'] == 1
    assert len(report['items']) == 2
    assert report['counts'] == {'succeeded': 2}
    assert all(item['has_output'] for item in report['items'])
    module.main()
    assert json.loads(report_path.read_text())['items'] == report['items']
    with Session(engine) as session:
        assert len(list(session.scalars(select(ImageJob)))) == 5
