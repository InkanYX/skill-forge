import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock
from contextlib import contextmanager

import pytest

from sqlalchemy.orm import Session

from test_auth import accounts, member
from test_competitor_monitor import create, queue, collector
from test_monitor_discovery import BODY, BASE, fixture_collector
from app.competitor_monitor_models import MonitorRun, MonitorDiscovery
from app.monitor_engine import process_one
from app.monitor_discovery import process_discovery
from app.monitor_sessions import acquire_browser_session


@pytest.mark.parametrize('worker', ['monitor', 'discovery'])
def test_workers_launch_temporary_context_and_close_on_failure(tmp_path, monkeypatch, worker):
    from app import monitor_collector, monitor_discovery
    module = monitor_collector if worker == 'monitor' else monitor_discovery
    page = MagicMock()
    page.goto.side_effect = RuntimeError('fixture navigation failed')
    closed = []
    @contextmanager
    def open_browser(network, profile, *, manual):
        assert profile is None
        try: yield page
        finally: closed.append(True)
    monkeypatch.setattr(module, 'open_monitor_browser', open_browser)
    expected = '打开商品页失败' if worker == 'monitor' else 'fixture navigation failed'
    with pytest.raises(Exception, match=expected):
        if worker == 'monitor':
            monitor_collector.collect({'platform': 'walmart', 'url':'https://www.walmart.com/ip/123'}, tmp_path, session_profile=None)
        else:
            monitor_discovery.discover(BODY, lambda *args: None, lambda: {}, tmp_path, None)
    assert closed == [True]


def test_session_lock_is_shared_across_processes_and_released(tmp_path):
    first = acquire_browser_session(tmp_path, 'alice', 'walmart')
    assert first is not None
    assert acquire_browser_session(tmp_path, 'alice', 'walmart') is None
    script = ('from pathlib import Path; import sys; from app.monitor_sessions import acquire_browser_session; '
              'lease=acquire_browser_session(Path(sys.argv[1]),"alice","walmart"); '
              'print("available" if lease else "busy"); lease and lease.release()')
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def other_process():
        result = subprocess.run([sys.executable, '-c', script, str(tmp_path)],
            capture_output=True, text=True, env=env, timeout=15, check=True)
        return result.stdout.strip()
    try:
        assert other_process() == 'busy'
        other = acquire_browser_session(tmp_path, 'bob', 'walmart')
        amazon = acquire_browser_session(tmp_path, 'alice', 'amazon')
        assert other is not None and amazon is not None
        other.release(); amazon.release()
    finally:
        first.release()
    assert other_process() == 'available'
    first.release()  # Idempotent cleanup.


def test_reuses_legacy_discovery_profile_without_copying(tmp_path):
    key = hashlib.sha256(b'alice').hexdigest()
    legacy = tmp_path / 'monitor-discovery-sessions' / key
    (legacy / 'Default').mkdir(parents=True)
    first = acquire_browser_session(tmp_path, 'alice', 'walmart')
    try:
        assert first.profile == legacy and first.reused
        assert not (tmp_path / 'monitor-browser-sessions' / key / 'walmart').exists()
        first.mark_verified()
        assert first.public_info()['last_human_verification_at']
        assert (legacy / '.skill-forge-session.json').exists()
        assert not any(word in json.dumps(first.public_info()) for word in ('cookie', str(tmp_path)))
    finally:
        first.release()
    second = acquire_browser_session(tmp_path, 'alice', 'walmart')
    try:
        assert second.profile == legacy and legacy.is_dir()
        assert second.public_info()['last_human_verification_at']
    finally:
        second.release()


def test_monitor_profile_has_priority_and_stays_account_isolated(tmp_path):
    key = hashlib.sha256(b'alice').hexdigest()
    canonical = tmp_path / 'monitor-browser-sessions' / key / 'walmart'
    legacy = tmp_path / 'monitor-discovery-sessions' / key
    (canonical / 'Default').mkdir(parents=True)
    (legacy / 'Default').mkdir(parents=True)
    lease = acquire_browser_session(tmp_path, 'alice', 'walmart')
    try:
        assert lease.profile == canonical and canonical.is_dir()
        assert legacy.is_dir()
        other = acquire_browser_session(tmp_path, 'bob', 'walmart')
        try:
            assert other.profile != lease.profile and other.handle.name != lease.handle.name
            assert not other.public_info()['last_human_verification_at']
        finally:
            other.release()
    finally:
        lease.release()


def test_workers_share_profile_and_busy_wait_does_not_consume_attempt(accounts):
    client, _, engine, directory = accounts
    target = create(client, url='https://www.walmart.com/ip/123')
    run = queue(client, target)
    discovery = client.post(BASE, json=BODY).json()
    with Session(engine) as session:
        owner = session.get(MonitorRun, run['id']).owner_id
    held = acquire_browser_session(directory, owner, 'walmart')
    try:
        assert process_one(engine, directory, collector=lambda *args: (_ for _ in ()).throw(AssertionError('must wait')))
        assert not process_discovery(engine, directory, collector=lambda *args: (_ for _ in ()).throw(AssertionError('must wait')))
        with Session(engine) as session:
            waiting = session.get(MonitorRun, run['id'])
            assert waiting.status == 'queued' and json.loads(waiting.attempts) == []
            assert waiting.error == '' and json.loads(waiting.observation)['browser_session_waiting']
            assert session.get(MonitorDiscovery, discovery['id']).status == 'queued'
    finally:
        held.release()
    profiles = []
    def monitor_collect(snapshot, destination, session_profile=None):
        profiles.append(session_profile)
        # A concurrent worker must wait while the collector owns the profile.
        assert not process_discovery(engine, directory, collector=fixture_collector)
        return collector()(snapshot, destination)
    assert process_one(engine, directory, collector=monitor_collect, timestamp=time.time()+6)
    def discovery_collect(settings, publish, control, destination, profile):
        profiles.append(profile)
        return fixture_collector(settings, publish, control, destination, profile)
    assert process_discovery(engine, directory, collector=discovery_collect)
    assert len(profiles) == 2 and profiles[0] is not None and profiles[0] == profiles[1]
    with Session(engine) as session:
        saved = session.get(MonitorRun, run['id'])
        assert len(json.loads(saved.attempts)) == 1
        assert json.loads(saved.observation)['browser_session']['mode'] == 'persistent'


def test_busy_account_does_not_block_other_accounts_discovery(accounts):
    client, _, engine, directory = accounts
    first = client.post(BASE, json=BODY).json()
    other, user = member(accounts, 'session-other')
    second = other.post(BASE, json=BODY).json()
    with Session(engine) as session:
        owner = session.get(MonitorDiscovery, first['id']).owner_id
    held = acquire_browser_session(directory, owner, 'walmart')
    try:
        assert process_discovery(engine, directory, collector=fixture_collector)
        with Session(engine) as session:
            assert session.get(MonitorDiscovery, first['id']).status == 'queued'
            assert session.get(MonitorDiscovery, second['id']).status == 'succeeded'
    finally:
        held.release()


def test_failed_collector_releases_browser_session(accounts):
    client, _, engine, directory = accounts
    job = client.post(BASE, json=BODY).json()
    def fail(*args):
        raise RuntimeError('fixture failure')
    assert process_discovery(engine, directory, collector=fail)
    with Session(engine) as session:
        owner = session.get(MonitorDiscovery, job['id']).owner_id
    lease = acquire_browser_session(directory, owner, 'walmart')
    assert lease is not None
    lease.release()


def test_real_browser_preserves_verified_site_storage_between_tasks(tmp_path):
    """Only synthetic browser state; no live site, credentials, or CAPTCHA."""
    from playwright.sync_api import sync_playwright
    first = acquire_browser_session(tmp_path, 'alice', 'walmart')
    assert first.profile is not None
    with sync_playwright() as driver:
        try:
            context = driver.chromium.launch_persistent_context(str(first.profile), channel='chrome', headless=True)
            try:
                context.route('**/*', lambda route: route.fulfill(body='<html><title>Session fixture</title></html>', content_type='text/html'))
                page = context.new_page()
                page.goto('https://www.walmart.com/ip/123')
                page.evaluate("localStorage.setItem('session-fixture', 'retained')")
                context.add_cookies([{'name':'session_fixture','value':'synthetic','url':'https://www.walmart.com','expires':time.time()+3600}])
                first.mark_verified()
            finally:
                context.close()
        finally:
            first.release()
        second = acquire_browser_session(tmp_path, 'alice', 'walmart')
        try:
            assert second.profile == first.profile and second.reused
            assert second.public_info()['last_human_verification_at']
            context = driver.chromium.launch_persistent_context(str(second.profile), channel='chrome', headless=True)
            try:
                context.route('**/*', lambda route: route.fulfill(body='<html>Fixture</html>', content_type='text/html'))
                page = context.new_page(); page.goto('https://www.walmart.com/ip/456')
                assert page.evaluate("localStorage.getItem('session-fixture')") == 'retained'
                assert any(c['name']=='session_fixture' for c in context.cookies())
            finally:
                context.close()
        finally:
            second.release()


def test_verification_timestamp_available_to_later_tasks(accounts):
    client, _, engine, directory = accounts
    job = client.post(BASE, json=BODY).json()
    def verified_collect(settings, publish, control, destination, profile):
        state = {'items': [], 'verification': {'challenge_id': '11111111-1111-1111-1111-111111111111'}}
        publish(state, 'waiting_for_verification')
        state.pop('verification')
        publish(state, 'running')
        return state, 'succeeded'
    assert process_discovery(engine, directory, collector=verified_collect)
    result = client.get(BASE + '/' + job['id']).json()['result']
    assert result['browser_session']['last_human_verification_at']
    with Session(engine) as session:
        owner = session.get(MonitorDiscovery, job['id']).owner_id
    lease = acquire_browser_session(directory, owner, 'walmart')
    try:
        assert lease.public_info()['last_human_verification_at'] == result['browser_session']['last_human_verification_at']
    finally:
        lease.release()


def test_amazon_retains_dedicated_profile_and_verification_timestamp(tmp_path):
    lease = acquire_browser_session(tmp_path, 'alice', 'amazon')
    try:
        assert lease.profile.name == 'amazon'
        assert lease.mark_verified()
        stamp = lease.public_info()['last_human_verification_at']
    finally:
        lease.release()
    lease = acquire_browser_session(tmp_path, 'alice', 'amazon')
    try:
        assert lease.public_info()['mode'] == 'persistent'
        assert lease.public_info()['last_human_verification_at'] == stamp
    finally:
        lease.release()
