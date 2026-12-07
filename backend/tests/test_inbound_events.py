import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import initialize_admin
from app.database import Base, make_engine
from app.inbound_events import InboundEvent, MAX_BODY, RECEIVER_PATH
from app.main import create_app

TOKEN = 'test-receiver-token-' + 'a' * 43
HEADERS = {'Authorization': 'Bearer ' + TOKEN}
EVENT = {'event_id': 'source-20261203-001', 'event_type': 'product.updated', 'data': {'sku': 'SAMPLE', 'name': '示例'}}


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    path = tmp_path / 'token'
    path.write_text(TOKEN, encoding='ascii')
    monkeypatch.setenv('SKILL_FORGE_INBOUND_TOKEN_FILE', str(path))
    engine = make_engine(f'sqlite:///{(tmp_path / "inbox.db").as_posix()}')
    Base.metadata.create_all(engine)
    initialize_admin(engine, 'admin', 'temporary-password')
    app = create_app(tmp_path / 'data', db_url=str(engine.url), enable_auth=True, start_image_worker=False)
    with TestClient(app, base_url='https://testserver') as client:
        yield client, engine, path, app
    engine.dispose()


def test_machine_auth_and_https_are_required(inbox):
    client, _, path, app = inbox
    assert client.post(RECEIVER_PATH, json=EVENT).status_code == 401
    assert client.post(RECEIVER_PATH, json=EVENT, headers={'Authorization': 'Bearer wrong'}).status_code == 401
    with TestClient(app) as http:
        # Forwarding headers from an untrusted remote cannot bypass the TLS gate.
        assert http.post(RECEIVER_PATH, json=EVENT, headers={**HEADERS, 'X-Forwarded-Proto': 'https'}).status_code == 426
    assert client.post('/api/products', json={}).status_code == 401
    client.post('/api/auth/login', json={'username': 'admin', 'password': 'temporary-password'})
    assert client.post(RECEIVER_PATH, json=EVENT).status_code == 401
    path.unlink()
    assert client.post(RECEIVER_PATH, json=EVENT, headers=HEADERS).status_code == 503


def test_idempotency_persistence_and_conflict(inbox):
    client, engine, _, _ = inbox
    result = client.post(RECEIVER_PATH, json=EVENT, headers=HEADERS)
    assert result.status_code == 201
    assert result.json()['status'] == 'received'
    repeated = client.post(RECEIVER_PATH, json=dict(reversed(list(EVENT.items()))), headers=HEADERS)
    assert repeated.status_code == 200 and repeated.json()['duplicate']
    assert repeated.json()['receipt_id'] == result.json()['receipt_id']
    assert client.post(RECEIVER_PATH, json={**EVENT, 'data': {'sku': 'CHANGED'}}, headers=HEADERS).status_code == 409
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(InboundEvent)) == 1
        assert json.loads(session.get(InboundEvent, result.json()['receipt_id']).payload) == EVENT


def test_parallel_retries_have_one_receipt(inbox):
    client, engine, _, _ = inbox
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.post(RECEIVER_PATH, json=EVENT, headers=HEADERS), range(4)))
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 201]
    assert len({r.json()['receipt_id'] for r in responses}) == 1


@pytest.mark.parametrize('raw', ['[]', '{}', '{"event_id":"x","event_type":"x","data":[]}',
    '{"event_id":"x","event_type":"x","data":{"n":NaN}}',
    '{"event_id":"x","event_type":"x","data":{"a":1,"a":2}}'])
def test_invalid_json_is_rejected_without_echoing_input(inbox, raw):
    client, _, _, _ = inbox
    result = client.post(RECEIVER_PATH, content=raw, headers={**HEADERS, 'Content-Type': 'application/json'})
    assert result.status_code == 422
    assert TOKEN not in result.text


def test_streaming_limit_and_media_type(inbox):
    client, _, _, _ = inbox
    assert client.post(RECEIVER_PATH, content='{}', headers=HEADERS).status_code == 415
    assert client.post(RECEIVER_PATH, json=EVENT, headers={**HEADERS, 'Content-Encoding': 'gzip'}).status_code == 415
    result = client.post(RECEIVER_PATH, content=iter([b'x' * 600000, b'x' * 600000]),
                         headers={**HEADERS, 'Content-Type': 'application/json'})
    assert result.status_code == 413


def test_receipts_are_admin_only(inbox):
    client, _, _, app = inbox
    receipt = client.post(RECEIVER_PATH, json=EVENT, headers=HEADERS).json()['receipt_id']
    path = '/api/integrations/saiwei/receipts'
    assert client.get(path, headers=HEADERS).status_code == 401
    client.post('/api/auth/login', json={'username': 'admin', 'password': 'temporary-password'})
    client.post('/api/auth/password', json={'current_password': 'temporary-password', 'new_password': 'changed-password'})
    assert client.get(path).json()['items'][0]['receipt_id'] == receipt
    assert client.get(path + '/' + receipt).json()['event'] == EVENT
    account = client.post('/api/admin/users', json={'username': 'member'}).json()
    with TestClient(app, base_url='https://testserver') as member:
        member.post('/api/auth/login', json={'username': 'member', 'password': account['temporary_password']})
        member.post('/api/auth/password', json={'current_password': account['temporary_password'], 'new_password': 'member-password'})
        assert member.get(path).status_code == 403
        assert member.get(path + '/' + receipt).status_code == 403
