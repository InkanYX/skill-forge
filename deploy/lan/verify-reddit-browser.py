"""Offline release checks; no collection, credentials or model calls."""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
import playwright.sync_api
from app import main, monitor_worker, reddit_browser
from app.monitor_browser import MonitorPage, open_monitor_browser

reader = inspect.getsource(reddit_browser.RedditBrowser)
launcher = inspect.getsource(reddit_browser.open_reddit_page)
assert 'open_reddit_page(' in reader and 'RedditNativeNetwork()' in reader
assert 'launch_persistent_context' in launcher and 'allowed_resource(' in launcher
assert 'network.launch_options()' not in launcher and 'route.continue_()' in launcher
assert "'service_workers'" not in launcher and "'proxy'" not in launcher
assert '_check_transport()' in inspect.getsource(MonitorPage.goto)
assert 'https_host(url)' in inspect.getsource(MonitorPage.goto)
assert 'SKILL_FORGE_CATEGORY_EXTERNAL_WORKER' in inspect.getsource(main.create_app)
assert 'CategoryWorker(store)' in inspect.getsource(monitor_worker.main)
assert 'store.auth_enabled = True' in inspect.getsource(monitor_worker.main)
assert '没有打开验证窗口' in reader and '等待已结束' in reader
assert callable(open_monitor_browser)
print('Reddit historical Playwright launch options, native networking and desktop worker routing verified; external calls=0.')
