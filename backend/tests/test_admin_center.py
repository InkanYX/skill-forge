import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin_policy import QuotaExceeded, reserve_attempt
from app.database import (AdminAudit, AdminIntegration, AdminSetting, AdminUsage, CreationProject,
                          ImageJob, ProductImageExperience, WorkflowCase)
from app.image_provider import GenerationError
from app.market_insights import MarketQuery, process_market_one
from app.standard_image_worker import process_standard_one
from app.team_libraries import case_rows, experience_rows, shared_case
from test_auth import accounts, member
from test_image_scheduler import enqueue
from test_team_sharing import completed
from app.product_research import collect_research
from test_product_research import FakeClient

ROOT = '/api/admin/center'


def test_management_routes_deny_members_and_keep_personal_isolation(accounts):
    admin, app, engine, _ = accounts
    client, user = member(accounts)
    for path in ('policy', 'tasks', 'content', 'integrations', 'audit', 'usage'):
        assert client.get(ROOT + '/' + path).status_code == 403
    assert client.put(ROOT + '/policy', json={}).status_code == 403
    assert client.put(ROOT + '/integrations/sellersprite', json={'revision': 0, 'enabled': False}).status_code == 403
    assert client.post(ROOT + '/tasks/image/' + str(uuid4()) + '/cancel', json={}).status_code == 403
    store = app.state.image_configs
    jobs = enqueue(store, user['id'], 2)
    data = admin.get(ROOT + '/tasks').json()
    assert {i['id'] for i in data['items']} == set(jobs)
    assert 'encrypted_key' not in json.dumps(data) and 'prompt' not in json.dumps(data)
    assert admin.get('/api/image-jobs/' + jobs[0]).status_code == 404
    assert admin.post(ROOT + '/tasks/image/' + jobs[0] + '/cancel', json={}).status_code == 200
    assert admin.post(ROOT + '/tasks/image/' + jobs[0] + '/cancel', json={}).status_code == 409
    with Session(engine) as session, session.begin():
        session.get(ImageJob, jobs[1]).status = 'running'
    assert admin.post(ROOT + '/tasks/image/' + jobs[1] + '/cancel', json={}).status_code == 409
    events = admin.get(ROOT + '/audit').json()['items']
    assert sum(item['action'] == 'task.cancel' for item in events) == 1


def test_policy_revisions_validation_and_atomic_daily_quota(accounts):
    admin, _, engine, _ = accounts
    _, user = member(accounts)
    config = admin.get(ROOT + '/policy').json()
    assert config['global_concurrency'] == 6 and config['account_concurrency'] == 2
    changed = config | {'daily_images': 1, 'accounts': {user['id']: {'daily_images': 2}}}
    assert admin.put(ROOT + '/policy', json=changed).status_code == 200
    assert admin.put(ROOT + '/policy', json=changed).status_code == 409
    def reserve(_):
        try: reserve_attempt(engine, user['id'], 'image', str(uuid4())); return True
        except QuotaExceeded: return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reserve, range(6))) == 2
    invalid = admin.get(ROOT + '/policy').json() | {'global_concurrency': 1}
    assert admin.put(ROOT + '/policy', json=invalid).status_code == 422
    assert admin.get(ROOT + '/usage').json()['items'][0]['attempts'] == 2


def test_quota_stops_paid_retry_and_does_not_stop_next_jobs(accounts):
    admin, app, engine, _ = accounts
    _, user = member(accounts)
    config = admin.get(ROOT + '/policy').json() | {'daily_images': 1}
    assert admin.put(ROOT + '/policy', json=config).status_code == 200
    identifiers = enqueue(app.state.image_configs, user['id'], 2)
    calls = []
    def executor(*args):
        calls.append(1)
        raise GenerationError('测试失败', diagnostic={'http_status': 500})
    assert process_standard_one(app.state.image_configs, executor)
    assert process_standard_one(app.state.image_configs, executor)
    assert calls == [1]
    with Session(engine) as session:
        assert all(session.get(ImageJob, identifier).status == 'failed' for identifier in identifiers)
        assert session.scalar(select(func.count()).select_from(AdminUsage)) == 1


def test_shared_secret_encrypted_redacted_and_disabled_without_fallback(accounts, monkeypatch):
    admin, _, engine, _ = accounts
    monkeypatch.setenv('SELLERSPRITE_MCP_SECRET_KEY', 'environment-old-key')
    secret = 'test-team-key-only-for-tests'
    reply = admin.put(ROOT + '/integrations/sellersprite', json={'revision': 0, 'enabled': True, 'api_key': secret})
    assert reply.status_code == 200
    from app.sellersprite import shared_key
    assert shared_key() == secret
    assert secret not in admin.get(ROOT + '/integrations').text
    assert secret not in admin.get(ROOT + '/audit').text
    with Session(engine) as session:
        assert secret not in session.get(AdminIntegration, 'sellersprite').encrypted_key
        assert secret not in ' '.join(session.scalars(select(AdminAudit.detail)))
    assert admin.put(ROOT + '/integrations/sellersprite', json={'revision': 0, 'enabled': False}).status_code == 409
    assert admin.put(ROOT + '/integrations/sellersprite', json={'revision': 1, 'enabled': False}).status_code == 200
    assert shared_key() == ''
    assert admin.put(ROOT + '/integrations/sellersprite', json={'revision': 2, 'enabled': True}).status_code == 200
    assert shared_key() == secret


def test_moderation_hides_shared_content_preserves_source_and_restores(accounts):
    admin, _, engine, _ = accounts
    client, user = member(accounts)
    project, _, _, share = completed(accounts, user['id'])
    assert admin.put(ROOT + '/content/project/' + share, json={'hidden': True, 'reason': '待审核'}).status_code == 200
    assert client.get('/api/team-shares/' + share).status_code == 404
    assert not client.get('/api/team-shares').json()['items']
    assert client.get('/api/creation-projects/' + project).status_code == 200
    assert admin.get(ROOT + '/content').json()['items'][0]['hidden']
    assert admin.put(ROOT + '/content/project/' + share, json={'hidden': False, 'reason': '已审核'}).status_code == 200
    assert client.get('/api/team-shares/' + share).status_code == 200
    with Session(engine) as session, session.begin():
        cid = str(uuid4())
        session.add(WorkflowCase(id=cid, owner_id=user['id'], project_id=project, title='测试案例', summary='',
                                 content='{}', request_id=str(uuid4()), created_at='2026-11-30'))
        experience = session.scalar(select(ProductImageExperience.id))
    for kind, identifier in (('case', cid), ('experience', experience)):
        assert admin.put(f'{ROOT}/content/{kind}/{identifier}', json={'hidden': True, 'reason': '待检查'}).status_code == 200
    with Session(engine) as session:
        assert shared_case(session, cid) is None and not case_rows(session)
        assert not experience_rows(session)
        assert session.get(WorkflowCase, cid) is not None
        assert session.get(ProductImageExperience, experience) is not None


def test_research_daily_quota_blocks_real_dispatch(accounts):
    admin, _, engine, _ = accounts
    _, user = member(accounts)
    config = admin.get(ROOT + '/policy').json() | {'daily_research': 1}
    assert admin.put(ROOT + '/policy', json=config).status_code == 200
    ids = [str(uuid4()), str(uuid4())]
    with Session(engine) as session, session.begin():
        for identifier in ids:
            session.add(MarketQuery(id=identifier, owner_id=user['id'], study_id=str(uuid4()), request_id=identifier,
                active_key=identifier, cache_key=identifier, provider='sellersprite', section='search', tool='category.search',
                arguments='{}', status='queued', result='{}', error='', created_at='2026-11-30', updated_at='2026-11-30'))
    calls = []
    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def call(self, *args): calls.append(1); return {'data': []}
    assert process_market_one(engine, {'sellersprite': Client})
    assert process_market_one(engine, {'sellersprite': Client})
    assert len(calls) == 1
    with Session(engine) as session:
        assert sorted(session.get(MarketQuery, identifier).status for identifier in ids) == ['failed', 'succeeded']


def test_configured_concurrency_is_shared_by_worker_paths(accounts):
    admin, app, _, _ = accounts
    _, user = member(accounts)
    config = admin.get(ROOT + '/policy').json() | {'global_concurrency': 1, 'account_concurrency': 1}
    assert admin.put(ROOT + '/policy', json=config).status_code == 200
    store = app.state.image_configs
    enqueue(store, user['id'], 1, status='running')
    enqueue(store, user['id'], 1)
    enqueue(store, str(uuid4()), 1, legacy=True)
    assert not process_standard_one(store, lambda *args: pytest.fail('configured limit bypassed'))
    from app.image_jobs import process_one
    assert not process_one(store.engine, store.directory, lambda *args: pytest.fail('legacy limit bypassed'))


def test_product_research_respects_same_daily_quota(accounts):
    admin, app, _, _ = accounts
    _, user = member(accounts)
    project, _, _, _ = completed(accounts, user['id'])
    config = admin.get(ROOT + '/policy').json() | {'daily_research': 1}
    assert admin.put(ROOT + '/policy', json=config).status_code == 200
    class Client(FakeClient):
        calls = []
    report = collect_research(app.state.image_configs, str(uuid4()), project,
        {'enabled': True, 'marketplace': 'US', 'competitor_asins': ['B000000001']}, client_factory=Client)
    assert len(Client.calls) == 1
    assert report['status'] == 'partial'


def test_missing_shared_key_file_is_not_regenerated(accounts):
    admin, _, _, directory = accounts
    assert admin.put(ROOT + '/integrations/sellersprite', json={'revision': 0, 'enabled': True,
        'api_key': 'test-only-key'}).status_code == 200
    key_path = directory / 'admin-integrations' / 'config-encryption.key'
    key_path.unlink()
    from app.sellersprite import shared_key
    assert shared_key() == '' and not key_path.exists()
    reply = admin.put(ROOT + '/integrations/sellersprite', json={'revision': 1, 'enabled': True, 'api_key': 'new-test-key'})
    assert reply.status_code == 503 and not key_path.exists()
