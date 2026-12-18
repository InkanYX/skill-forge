"""Offline HTML responses through real DrissionPage/CDP, no external requests."""
import base64
import fnmatch
import json
from contextlib import contextmanager
from types import SimpleNamespace

from app.monitor_browser import open_monitor_browser


class FixturePage:
    def __init__(self, page):
        self.page = page
        self.routes = []
        page.tab.driver.set_callback('Fetch.requestPaused', self._paused,
                                     immediate=page.network.platform == 'reddit')
        page.tab.run_cdp('Fetch.enable', patterns=[{'urlPattern': '*', 'requestStage': 'Request'}])

    def __getattr__(self, name):
        return getattr(self.page, name)

    def _paused(self, **event):
        owner = self
        class Route:
            request = SimpleNamespace(url=event['request']['url'])
            def fulfill(self, body='', status=200, headers=None, content_type='text/html', **kwargs):
                if 'json' in kwargs:
                    body = json.dumps(kwargs['json'])
                    content_type = 'application/json'
                if isinstance(body, str): body = body.encode('utf-8')
                merged = {'Content-Type': content_type, **(headers or {})}
                owner.page.respond_to_paused('Fetch.fulfillRequest', requestId=event['requestId'], responseCode=status,
                    responseHeaders=[{'name':k, 'value':v} for k,v in merged.items()], body=base64.b64encode(body).decode())
            def abort(self):
                owner.page.respond_to_paused('Fetch.failRequest', requestId=event['requestId'], errorReason='BlockedByClient')
        route = Route()
        for pattern, handler in reversed(self.routes):
            if fnmatch.fnmatchcase(route.request.url, pattern):
                handler(route)
                return
        route.abort()

    def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    def goto(self, url, **options):
        if url == 'about:blank':
            return self.page.tab.get(url, retry=0)
        return self.page.goto(url, **options)

    def set_content(self, html):
        self.page.tab.run_cdp('Page.setDocumentContent', frameId=self.page.root_frame, html=html)


@contextmanager
def fixture_browser(network, profile, *, manual=False):
    with open_monitor_browser(network, profile, manual=manual) as page:
        yield FixturePage(page)
