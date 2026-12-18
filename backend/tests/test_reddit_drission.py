"""Persistent Reddit reader and legacy dispatcher regressions; offline only."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app import monitor_browser, reddit_browser
from app.category_sources import SourceError


@pytest.fixture(autouse=True)
def offline_browser_dns(monkeypatch):
    from playwright.sync_api import BrowserType

    launch = BrowserType.launch_persistent_context
    def offline_launch(self, *args, **kwargs):
        # Test-only browser DNS denies every hostname, including background
        # traffic. Page fixtures are fulfilled before a connection is needed.
        kwargs['args'] = ['--host-resolver-rules=MAP * ~NOTFOUND']
        return launch(self, *args, **kwargs)
    monkeypatch.setattr(BrowserType, 'launch_persistent_context', offline_launch)


def test_reddit_search_and_comment_reader_on_real_playwright(tmp_path, monkeypatch):
    url = 'https://www.reddit.com/r/carport/comments/abc/metal_carport/'
    navigation = []
    real_open = reddit_browser.open_reddit_page
    @contextmanager
    def opened(network, profile, *, manual):
        assert network.platform == 'reddit' and Path(profile) == tmp_path / 'account-reddit'
        assert not manual
        network.resolve = MagicMock(side_effect=ValueError('offline_fixture'))
        with real_open(network, profile, manual=False) as page:
            page.on('request', lambda request: navigation.append(request.url) if request.is_navigation_request() else None)
            page.route('https://www.reddit.com/', lambda route: route.fulfill(content_type='text/html', body='''
                <main><h1>Reddit home</h1></main>'''))
            page.route('https://www.reddit.com/search/*', lambda route: route.fulfill(
                content_type='text/html', body=f'<a href="{url}">Metal carport owner discussion</a>'))
            page.route(url, lambda route: route.fulfill(content_type='text/html', body='''
                <shreddit-post id="t3_abc" view-context="CommentsPage"
                  post-title="Metal carport snow failure" created-timestamp="2026-12-17T00:00:00Z" comment-count="3">
                  <div slot="text-body">My metal carport roof collapsed in snow.</div>
                </shreddit-post>
                <shreddit-comment thingid="t1_x" parentid="t3_abc" created="2026-12-17T00:00:00Z"
                  permalink="/r/carport/comments/abc/comment/x/">
                  <div slot="comment"><p>The roof needs stronger anchors.</p></div>
                </shreddit-comment>'''))
            yield page
    monkeypatch.setenv('SKILL_FORGE_REDDIT_HEADED', '0')
    monkeypatch.setattr(reddit_browser, 'open_reddit_page', opened)
    with reddit_browser.RedditBrowser(tmp_path / 'account-reddit', lambda **_: None) as browser:
        found = browser.search('metal carport')
        assert found == [{'url': url, 'title': 'Metal carport owner discussion'}]
        assert navigation[0] == 'https://www.reddit.com/'
        assert '/search/?q=metal+carport' in navigation[1]
        assert 'type=posts' in navigation[1]
        browser.open(url)
        assert browser.page.locator('shreddit-post').count() == 1
        assert browser.page.evaluate(reddit_browser.POST_SCRIPT)['post_id'] == 't3_abc'
        result = browser.post(url, 1)
        assert result['text'] == 'My metal carport roof collapsed in snow.'
        assert result['comments'][0]['text'] == 'The roof needs stronger anchors.'
        assert result['comments'][0]['comment_id'] == 't1_x'
        from playwright.sync_api import Error
        with pytest.raises(Error):
            browser.page.goto('https://www.walmart.com/ip/123')


def fake_browser(tmp_path, *, headed=True):
    browser = reddit_browser.RedditBrowser(tmp_path, MagicMock())
    browser.page, browser.headed = MagicMock(), headed
    browser.page.is_closed.return_value = False
    return browser


def test_headless_challenge_does_not_claim_a_window_opened(tmp_path):
    browser = fake_browser(tmp_path, headed=False)
    browser.page.locator.return_value.inner_text.return_value = 'Prove your humanity'
    with pytest.raises(SourceError, match='没有打开验证窗口'):
        browser.check_verification()
    browser.page.bring_to_front.assert_not_called()
    assert not any('phase' in call.kwargs for call in browser.progress.call_args_list)


def test_human_verification_resumes_same_page_without_challenge_clicks(tmp_path):
    browser = fake_browser(tmp_path)
    browser.page.locator.return_value.inner_text.side_effect = ['Prove your humanity', 'Owner discussion']
    assert browser.check_verification()
    browser.page.bring_to_front.assert_called_once()
    assert [call.kwargs['phase'] for call in browser.progress.call_args_list if 'phase' in call.kwargs] == ['verification_required', 'reading']
    browser.page.locator.return_value.click.assert_not_called()
    browser.page.goto.assert_not_called()


def test_expired_verification_reports_retry_instead_of_waiting_forever(tmp_path, monkeypatch):
    browser = fake_browser(tmp_path)
    browser.page.locator.return_value.inner_text.return_value = 'Prove your humanity'
    monkeypatch.setattr(reddit_browser.time, 'monotonic', MagicMock(side_effect=[0, 181]))
    with pytest.raises(SourceError, match='等待已结束'):
        browser.check_verification()


def test_plain_http_denial_is_not_treated_as_human_verification(tmp_path):
    browser = fake_browser(tmp_path)
    browser.page.goto.return_value = SimpleNamespace(status=403)
    browser.page.locator.return_value.inner_text.return_value = 'Access denied'
    with pytest.raises(SourceError, match='HTTP 403'):
        browser.open('https://www.reddit.com/search/?q=carport')
    browser.page.goto.assert_called_once()


def test_network_security_denial_records_http_status_without_verification_wait(tmp_path):
    browser = fake_browser(tmp_path)
    browser.page.goto.return_value = SimpleNamespace(status=403)
    browser.page.locator.return_value.inner_text.return_value = "You've been blocked by network security."
    with pytest.raises(SourceError, match='HTTP 403.*网络安全策略'):
        browser.open('https://www.reddit.com/search/?q=carport')
    browser.page.wait_for_timeout.assert_not_called()
    browser.page.bring_to_front.assert_not_called()
    browser.progress.assert_any_call(http_status=403)
    browser.progress.assert_any_call(access_check={'stage': 'startup',
        'matched_phrase': 'blocked by network security', 'classification': 'page_text_match'})


@pytest.mark.parametrize('timeout_class', [TimeoutError, PlaywrightTimeoutError])
def test_browser_control_timeout_is_not_misreported_as_dns_or_verification(tmp_path, timeout_class):
    browser = fake_browser(tmp_path)
    browser.network = MagicMock()
    browser.network.public_info.return_value = {'dns_resolver': 'cloudflare', 'connected': 12}
    browser.page.goto.side_effect = timeout_class('Runtime.evaluate contains private diagnostic arguments')
    with pytest.raises(SourceError, match='页面控制通道超时'):
        browser.open('https://www.reddit.com/search/?q=carport')
    browser.progress.assert_called_once_with(
        network={'dns_resolver': 'cloudflare', 'connected': 12},
        browser_error={'stage': 'navigation', 'type': 'TimeoutError'})


def test_owner_cookies_survive_close_and_reopen_without_external_navigation(tmp_path, monkeypatch):
    from app.monitor_network import BrowserNetwork

    monkeypatch.setenv('SKILL_FORGE_REDDIT_CHANNEL', 'chrome')
    profile = tmp_path / 'owner-session'
    for initial in (True, False):
        with BrowserNetwork('reddit') as network:
            network.resolve = MagicMock(side_effect=ValueError('offline_fixture'))
            with reddit_browser.open_reddit_page(network, profile, manual=False) as page:
                assert page.url == 'about:blank'
                if initial:
                    page.context.add_cookies([{'name': 'offline_regression', 'value': 'retained',
                        'domain': 'www.reddit.com', 'path': '/', 'secure': True,
                        'expires': 2000000000}])
                else:
                    assert any(cookie['name'] == 'offline_regression' and cookie['value'] == 'retained'
                        for cookie in page.context.cookies())


@pytest.mark.parametrize('channel', ['', 'chrome', 'msedge'])
def test_historical_launcher_options_and_allowlist(tmp_path, monkeypatch, channel):
    import playwright.sync_api

    runtime = MagicMock()
    context = runtime.chromium.launch_persistent_context.return_value
    context.pages = []
    manager = MagicMock()
    manager.__enter__.return_value = runtime
    monkeypatch.setattr(playwright.sync_api, 'sync_playwright', lambda: manager)
    monkeypatch.setenv('SKILL_FORGE_MONITOR_BROWSER_CHANNEL', 'chrome')
    if channel:
        monkeypatch.setenv('SKILL_FORGE_REDDIT_CHANNEL', channel)
    else:
        monkeypatch.delenv('SKILL_FORGE_REDDIT_CHANNEL', raising=False)
    network = MagicMock()
    network.launch_options.return_value = {'proxy': {'server': 'http://127.0.0.1:12345'}, 'args': ['--disable-quic']}
    with reddit_browser.open_reddit_page(network, tmp_path, manual=True) as page:
        assert page is context.new_page.return_value
        options = runtime.chromium.launch_persistent_context.call_args
        assert options.args == (str(tmp_path),)
        expected = {'headless': False, 'viewport': {'width': 1400, 'height': 1000}}
        if channel:
            expected['channel'] = channel
        assert options.kwargs == expected
        network.launch_options.assert_not_called()
        guard = context.route.call_args.args[1]
        allowed, denied = MagicMock(), MagicMock()
        allowed.request.url = 'https://www.redditstatic.com/script.js'
        denied.request.url = 'https://127.0.0.1/admin'
        guard(allowed)
        guard(denied)
        allowed.continue_.assert_called_once()
        network.guard.assert_not_called()
        denied.abort.assert_called_once()
    context.close.assert_called_once()
    manager.__exit__.assert_called_once()


def test_full_collection_preserves_real_http_denial_and_never_retries(tmp_path, monkeypatch):
    requests = []
    real_open = reddit_browser.open_reddit_page

    @contextmanager
    def opened(network, profile, *, manual):
        network.resolve = MagicMock(side_effect=ValueError('offline_fixture'))
        with real_open(network, profile, manual=False) as page:
            page.route('**/*', lambda route: route.abort())
            def deny(route):
                requests.append(route.request.url)
                route.fulfill(status=403, content_type='text/html', body="<body>You've been blocked by network security.</body>")
            page.route('https://www.reddit.com/', deny)
            yield page

    monkeypatch.setenv('SKILL_FORGE_REDDIT_HEADED', '0')
    monkeypatch.setattr(reddit_browser, 'open_reddit_page', opened)
    rows, result = reddit_browser.collect_reddit(
        {'keywords': ['bike tent'], 'days': 365, 'page_limit': 3}, tmp_path / 'profile')
    assert not rows
    assert result['status'] == 'failed'
    assert result['http_status'] == 403
    assert 'HTTP 403' in result['error'] and '网络安全策略' in result['error']
    assert len(requests) == 1
    assert requests[0] == 'https://www.reddit.com/'
    assert result['attempted'] == 0
    assert result['access_check']['stage'] == 'homepage'
    assert result['access_check']['matched_phrase'] == 'blocked by network security'


def test_later_query_keeps_session_and_does_not_reopen_homepage(tmp_path):
    browser = fake_browser(tmp_path)
    browser.open = MagicMock()
    browser.check_verification = MagicMock(return_value=False)
    browser.search('metal carport')
    browser.search('bike tent')
    assert [call.args[0] for call in browser.open.call_args_list] == [
        'https://www.reddit.com/',
        'https://www.reddit.com/search/?q=metal+carport&type=posts',
        'https://www.reddit.com/search/?q=bike+tent&type=posts']
    browser.page.locator.return_value.first.fill.assert_not_called()


def test_existing_page_denial_stops_next_query_before_navigation(tmp_path):
    browser = fake_browser(tmp_path)
    browser.homepage_ready = True
    browser.open = MagicMock()
    browser.page.locator.return_value.inner_text.return_value = 'Your request has been blocked'
    with pytest.raises(SourceError, match='拒绝'):
        browser.search('bike tent')
    browser.open.assert_not_called()


def test_reddit_request_continues_while_document_event_queue_is_busy(monkeypatch):
    """Exercise the real event dispatcher without opening Chrome or the network."""
    from threading import Event, Thread
    from DrissionPage._base.driver import Driver

    monkeypatch.setattr(Driver, 'start', lambda self: None)
    driver = Driver('offline', '127.0.0.1:0')
    started, release, continued = Event(), Event(), Event()
    tab = MagicMock()
    tab.driver = driver

    def command(name, **kwargs):
        if name == 'Page.getFrameTree':
            return {'frameTree': {'frame': {'id': 'main'}}}
        if name == 'Fetch.continueRequest':
            continued.set()
        return {}

    tab.run_cdp.side_effect = command
    monitor_browser.MonitorPage(tab, SimpleNamespace(platform='reddit'))

    def loading_document(**kwargs):
        started.set()
        release.wait(3)

    driver.set_callback('Page.domContentEventFired', loading_document)
    driver.is_running = True
    event_thread = Thread(target=driver._handle_event_loop, daemon=True)
    event_thread.start()
    try:
        driver.event_queue.put({'method': 'Page.domContentEventFired', 'params': {}})
        assert started.wait(1)
        event = {'method': 'Fetch.requestPaused', 'params': {
            'requestId': 'paused', 'frameId': 'main', 'request': {'url': 'https://www.reddit.com/search/'}}}
        handler = driver.immediate_event_handlers.get(event['method'])
        if handler:
            driver._handle_immediate_event(handler, event['params'])
        else:
            driver.event_queue.put(event)
        assert continued.wait(1), 'Navigation must continue before the document callback completes'
        assert not release.is_set()
    finally:
        release.set()
        driver.is_running = False
        event_thread.join(2)
        immediate = driver._handle_immediate_event_th
        if immediate:
            immediate.join(2)


def test_browser_start_failure_does_not_start_forwarding_proxy(tmp_path, monkeypatch):
    from app import monitor_network
    network = MagicMock()
    monkeypatch.setattr(monitor_network, 'BrowserNetwork', lambda platform: network)
    monkeypatch.setattr(reddit_browser, 'open_reddit_page', MagicMock(side_effect=RuntimeError('setup failed')))
    with pytest.raises(SourceError, match='独立浏览器启动失败'):
        with reddit_browser.RedditBrowser(tmp_path, lambda **_: None):
            pass
    network.__enter__.assert_not_called()


def test_monitor_manual_flag_also_opens_reddit_visibly(tmp_path, monkeypatch):
    monkeypatch.delenv('SKILL_FORGE_REDDIT_HEADED', raising=False)
    monkeypatch.setenv('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION', '1')
    factory = MagicMock()
    monkeypatch.setattr(reddit_browser, 'open_reddit_page', factory)
    with reddit_browser.RedditBrowser(tmp_path, lambda **_: None):
        pass
    assert factory.call_args.kwargs['manual'] is True


def test_api_does_not_start_competing_category_worker(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    factory = MagicMock()
    monkeypatch.setenv('SKILL_FORGE_CATEGORY_EXTERNAL_WORKER', '1')
    monkeypatch.setattr(main, 'CategoryWorker', factory)
    app = main.create_app(tmp_path, db_url=f'sqlite:///{(tmp_path / "state.db").as_posix()}',
        start_image_worker=False, start_category_worker=True, enable_auth=False)
    with TestClient(app) as client:
        assert client.get('/api/health').status_code == 200
    factory.assert_not_called()


def test_desktop_process_runs_category_worker_with_owner_authentication(tmp_path, monkeypatch):
    from app import monitor_worker
    engine, monitor, category, store = [MagicMock() for _ in range(4)]
    monitor.thread.is_alive.return_value = category.thread.is_alive.return_value = False
    monkeypatch.setenv('SKILL_FORGE_CATEGORY_EXTERNAL_WORKER', '1')
    monkeypatch.setattr(monitor_worker, 'database_url', lambda: 'sqlite://')
    monkeypatch.setattr(monitor_worker, 'make_engine', lambda _: engine)
    monkeypatch.setattr(monitor_worker, 'data_directory', lambda: tmp_path)
    monkeypatch.setattr(monitor_worker, 'ImageConfigStore', lambda *args: store)
    monkeypatch.setattr(monitor_worker, 'MonitorWorker', lambda *args: monitor)
    factory = MagicMock(return_value=category)
    monkeypatch.setattr(monitor_worker, 'CategoryWorker', factory)
    monkeypatch.setattr(monitor_worker, 'Event', MagicMock(return_value=MagicMock()))
    monkeypatch.setattr(monitor_worker.signal, 'signal', lambda *args: None)
    monitor_worker.main()
    assert store.auth_enabled is True
    factory.assert_called_once_with(store)
    monitor.start.assert_called_once()
    category.start.assert_called_once()
    category.stop.assert_called_once()
    monitor.stop.assert_called_once()
    engine.dispose.assert_called_once()
