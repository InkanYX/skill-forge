import json
from uuid import uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import CreationProject, CreationExecution, ImageJob, UserAccount
from app.creation_projects import process_creation_one
from app.image_provider import GenerationError
from app.standard_image_worker import process_standard_one
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard
from test_project_delivery import submitted, executor
from test_image_retry import fail


def update(client):
    current = client.get('/api/image-configs').json()
    response = client.put('/api/image-configs', json={'base_url': current['base_url'],
        'model_names': ['planner', 'image-editor', 'new-planner', 'new-image'],
        'planning_model_name': 'new-planner', 'image_model_name': 'new-image',
        'model_options': {'new-planner': {'text_parameters': {'temperature': 0.3}},
            'new-image': {'request_parameters': {'quality': 'high'}}}})
    assert response.status_code == 200, response.text
    return response.json()


def test_save_syncs_owned_projects_and_queued_images_but_preserves_history(project_setup):
    client, store, engine, directory, _ = project_setup
    source = submitted(project_setup)
    assert process_standard_one(store, fail)
    original = client.get('/api/image-jobs/' + source['images'][0]['id']).json()
    queued_id = source['images'][1]['id']
    with Session(engine) as session, session.begin():
        session.add(CreationProject(id=str(uuid4()), owner_id='another-account', title='Private',
            content=json.dumps({'planning_model': 'private-planner', 'image_model': 'private-image'}),
            created_at='2026-12-04', updated_at='2026-12-04'))
    update(client)
    current = client.get('/api/creation-projects/' + source['id']).json()
    assert current['settings']['planning_model'] == 'new-planner'
    assert current['settings']['image_model'] == 'new-image'
    queued = client.get('/api/image-jobs/' + queued_id).json()
    assert queued['model_name'] == queued['execution_profile']['model'] == 'new-image'
    assert queued['execution_profile']['parameters'] == {'quality': 'high', 'size': '1464x600'}
    assert queued['prompt'] == source['images'][1]['prompt']
    assert queued['execution_profile']['reference_manifest'] == source['images'][1]['execution_profile']['reference_manifest']
    assert client.get('/api/image-jobs/' + original['id']).json()['execution_profile'] == original['execution_profile']
    with Session(engine) as session:
        other = session.scalar(select(CreationProject).where(CreationProject.owner_id == 'another-account'))
        assert json.loads(other.content)['planning_model'] == 'private-planner'
    captured = []
    def generate(target, profile, key, prompt, reference):
        captured.append(profile['model'])
        return executor(target, profile, key, prompt, reference)
    assert process_standard_one(store, generate)
    assert captured == ['new-image']


def test_queued_planning_and_stale_form_submission_use_latest_defaults(project_setup):
    client, store, engine, directory, project = project_setup
    request_id = str(uuid4())
    url = '/api/creation-projects/' + project['id']
    response = client.post(url + '/stages/analysis', json={'revision': project['revision'], 'request_id': request_id})
    assert response.status_code == 202, response.text
    update(client)
    with Session(engine) as session:
        payload = json.loads(session.get(CreationExecution, request_id).input)
        assert payload['profile']['model'] == payload['settings']['planning_model'] == 'new-planner'
        assert payload['profile']['parameters'] == {'temperature': 0.3}
    calls = []
    def planner(store, identifier, project_id, payload, stage):
        calls.append(payload['profile']['model'])
        raise GenerationError('Mock stop before any paid request')
    assert process_creation_one(store, planner)
    current = client.get(url).json()
    response = client.post(url + '/stages/analysis', json={'revision': current['revision'],
        'request_id': str(uuid4()), 'planning_model': 'image-editor'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store, planner)
    assert calls == ['new-planner', 'new-planner']
    response = client.post('/api/creation-projects', json={'title': 'Fresh project with stale form',
        'goal': 'Test', 'planning_model': 'image-editor', 'image_model': 'planner'})
    assert response.status_code == 201, response.text
    assert response.json()['settings']['planning_model'] == 'new-planner'
    assert response.json()['settings']['image_model'] == 'new-image'


def test_running_image_snapshot_is_unchanged_by_configuration_save(project_setup):
    client, store, engine, directory, _ = project_setup
    source = submitted(project_setup)
    identifier = source['images'][0]['id']
    with Session(engine) as session, session.begin():
        row = session.get(ImageJob, identifier)
        row.status = 'running'
        before = row.execution_profile
    update(client)
    with Session(engine) as session:
        row = session.get(ImageJob, identifier)
        assert row.execution_profile == before and row.model_name == 'image-editor'


def test_restart_latest_brief_uses_normal_guards_current_defaults_and_is_idempotent(project_setup):
    import importlib.util
    from pathlib import Path
    client, store, engine, directory, _ = project_setup
    project = confirmed_project(project_setup)
    url = '/api/creation-projects/' + project['id']
    source_id = str(uuid4())
    response = client.post(url + '/stages/brief', json={'revision': project['revision'],
        'request_id': source_id, 'instruction': '保留全部已确认产品事实，突出庭院生活场景。', 'brief_mode': 'replan'})
    assert response.status_code == 202, response.text
    def stop(*args): raise GenerationError('mock failure')
    assert process_creation_one(store, stop)
    with Session(engine) as session, session.begin():
        owner = session.get(CreationProject, project['id']).owner_id
        session.add(UserAccount(id=owner, username='restart-test', display_name='Restart Test',
            password_hash='unused', created_at='2026-12-04'))
    update(client)
    path = Path(__file__).resolve().parents[2] / 'deploy/lan/restart-latest-brief.py'
    spec = importlib.util.spec_from_file_location('restart_brief_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    request_id = str(uuid4())
    assert module.restart_latest(store, 'restart-test', request_id) == request_id
    assert module.restart_latest(store, 'restart-test', request_id) == request_id
    with Session(engine) as session:
        row = session.get(CreationExecution, request_id)
        payload = json.loads(row.input)
        assert row.status == 'queued' and payload['profile']['model'] == 'new-planner'
        assert payload['content_planning']['mode'] == 'replan'
        assert payload['instruction'] == '保留全部已确认产品事实，突出庭院生活场景。'
        assert session.get(CreationExecution, source_id).status == 'failed'
