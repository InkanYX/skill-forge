import json

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import ImageConfiguration, DatabaseConfigStore
from app.image_configurations import ImageConfigStore
from app.main import create_app
from test_auth import accounts, member
from test_standard_images import standard, save, KEY


def test_real_app_restart_keeps_private_keys_and_blank_save(accounts):
    admin, _, engine, directory = accounts
    alice, _ = member(accounts, 'alice'); bob, _ = member(accounts, 'bob')
    settings = {'base_url': 'https://models.example.com/v1', 'api_key': KEY, 'model_name': 'image-test', 'model_names': ['image-test']}
    first = alice.put('/api/image-configs', json=settings).json()
    second = bob.put('/api/image-configs', json={**settings, 'api_key': KEY+'bob'}).json()
    app = create_app(directory, db_url=str(engine.url), enable_auth=True, enable_standard=True, start_image_worker=False)
    with TestClient(app) as client:
        client.cookies.update(alice.cookies)
        response = client.get('/api/image-configs')
        assert response.status_code == 200 and response.json()['id'] == first['id'] and response.json()['has_api_key']
        assert KEY not in response.text and 'encrypted_api_key' not in response.text
        updated = client.put('/api/image-configs', json={'base_url': settings['base_url'], 'name': '改名不换密钥'})
        assert updated.status_code == 200, updated.text
        assert updated.json()['revision'] == first['revision']
        assert client.put('/api/image-configs', json={'base_url': 'https://different.example.com/v1'}).status_code == 422
        client.cookies.clear(); client.cookies.update(bob.cookies)
        assert client.get('/api/image-configs').json()['id'] == second['id']
        client.cookies.clear(); client.cookies.update(admin.cookies)
        assert client.get('/api/image-configs').json() is None
    assert app.state.image_configs.key(first['id'], first['revision']) == KEY
    assert app.state.image_configs.key(second['id'], second['revision']) == KEY+'bob'


def test_missing_or_wrong_encryption_file_never_regenerates_or_leaks(standard):
    client, _, engine, directory = standard
    config = save(client)
    original = (directory/'config-encryption.key').read_bytes()
    (directory/'config-encryption.key').unlink()
    restarted = ImageConfigStore(engine, directory)
    with pytest.raises(HTTPException) as error:
        restarted.key(config['id'], config['revision'])
    assert error.value.status_code == 503 and '缺失' in error.value.detail
    assert not (directory/'config-encryption.key').exists()
    with pytest.raises(HTTPException) as error:
        DatabaseConfigStore(directory, engine)._cipher()
    assert error.value.status_code == 503
    assert not (directory/'config-encryption.key').exists()
    (directory/'config-encryption.key').write_bytes(Fernet.generate_key())
    with pytest.raises(HTTPException) as error:
        restarted.key(config['id'], config['revision'])
    assert error.value.status_code == 503 and KEY not in error.value.detail
    (directory/'config-encryption.key').write_bytes(original)
    assert restarted.key(config['id'], config['revision']) == KEY


@pytest.mark.parametrize('field,value', [('owner', 'another-account'), ('base_url', 'https://swapped.example/v1'), ('revision', 'changed-revision')])
def test_ciphertext_cannot_be_rebound_to_other_account_address_or_revision(standard, field, value):
    client, _, engine, directory = standard
    config = save(client)
    with Session(engine) as session, session.begin():
        row = session.get(ImageConfiguration, config['id'])
        setattr(row, field, value)
        revision = row.revision
    with pytest.raises(HTTPException) as error:
        ImageConfigStore(engine, directory).key(config['id'], revision)
    assert error.value.status_code == 503


def test_revocation_survives_restart_and_other_worker_cache(accounts):
    admin, app, engine, directory = accounts
    alice, user = member(accounts, 'alice')
    config = alice.put('/api/image-configs', json={'base_url': 'https://models.example/v1', 'api_key': KEY}).json()
    stale = ImageConfigStore(engine, directory)
    stale.keys[config['id']] = (config['revision'], KEY)
    assert admin.put('/api/admin/users/'+user['id'], json={'is_active': False, 'display_name': 'alice'}).status_code == 200
    with Session(engine) as session:
        assert session.get(ImageConfiguration, config['id']).encrypted_api_key == ''
    assert stale.key(config['id'], config['revision']) is None
    assert ImageConfigStore(engine, directory).key(config['id'], config['revision']) is None


def test_legacy_config_needs_one_save_without_changing_revision(standard):
    client, store, engine, directory = standard
    config = save(client)
    with Session(engine) as session, session.begin():
        session.get(ImageConfiguration, config['id']).encrypted_api_key = ''
    store.keys.clear()
    assert not client.get('/api/image-configs').json()['has_api_key']
    restored = save(client)
    assert restored['revision'] == config['revision']
    assert ImageConfigStore(engine, directory).key(config['id'], config['revision']) == KEY
    with Session(engine) as session:
        encrypted = session.get(ImageConfiguration, config['id']).encrypted_api_key
        assert KEY not in encrypted
        decoded = json.loads(Fernet((directory/'config-encryption.key').read_bytes()).decrypt(encrypted.encode()))
        assert decoded['config_id'] == config['id'] and decoded['api_key'] == KEY
