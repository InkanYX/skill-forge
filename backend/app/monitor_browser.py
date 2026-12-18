"""DrissionPage browser control with the monitor's small DOM interface.

No Playwright runtime, injected identity scripts or challenge interactions.
The public-IP proxy remains the network boundary for every browser connection.
"""
import base64
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from app.monitor_network import https_host


VISIBLE = 'n=>!!n.getClientRects().length&&getComputedStyle(n).visibility!=="hidden"&&getComputedStyle(n).display!=="none"'


def _match(value):
    if isinstance(value, re.Pattern):
        return f'v=>new RegExp({json.dumps(value.pattern)},{json.dumps("i" if value.flags & re.I else "")}).test(v)'
    return f'v=>v==={json.dumps(value)}'


class Locator:
    def __init__(self, page, expression='[document]'):
        self.page, self.expression = page, expression

    def _derive(self, expression):
        return Locator(self.page, expression)

    def locator(self, selector):
        if selector == '..':
            return self._derive(f'({self.expression}).map(n=>n.parentElement).filter(Boolean)')
        return self._derive(f'({self.expression}).flatMap(n=>Array.from(n.querySelectorAll({json.dumps(selector)})))')

    def get_by_role(self, role, name):
        selectors = {'button': 'button,[role="button"],input[type="button"],input[type="submit"]'}
        if role not in selectors:
            raise ValueError('Unsupported monitor role')
        source = self.locator(selectors[role]).expression
        accessible = 'n.getAttribute("aria-label")||(n.getAttribute("aria-labelledby")||"").split(/\\s+/).map(id=>document.getElementById(id)?.textContent||"").join(" ").trim()||n.innerText||n.value||n.textContent||""'
        return self._derive(f'({source}).filter(n=>({_match(name)})(({accessible}).trim()))')

    def get_by_text(self, pattern):
        source = self.locator('*').expression
        match = _match(pattern)
        return self._derive(f'({source}).filter(n=>({match})((n.innerText||n.textContent||"").trim())&&!Array.from(n.children).some(c=>({match})((c.innerText||c.textContent||"").trim())))')

    @property
    def first(self):
        return self.nth(0)

    def nth(self, index):
        return self._derive(f'({self.expression}).slice({index},{index + 1})')

    def filter(self, *, visible):
        return self._derive(f'({self.expression}).filter(n=>({VISIBLE})(n)==={str(visible).lower()})')

    def evaluate_all(self, script):
        self.page._check_transport()
        return self.page.tab.run_js(f'return ({script})({self.expression});')

    def evaluate(self, script, arg=None):
        self.page._check_transport()
        return self.page.tab.run_js(f'return ({script})(({self.expression})[0],arguments[0]);', *((arg,) if arg is not None else ()))

    def count(self):
        return self.evaluate_all('nodes=>nodes.length')

    def all(self):
        return [self.nth(i) for i in range(self.count())]

    def all_text_contents(self):
        return self.evaluate_all('nodes=>nodes.map(n=>n.textContent||"")')

    def is_visible(self):
        return bool(self.evaluate_all(f'nodes=>nodes.length&&({VISIBLE})(nodes[0])'))

    def wait_for(self, *, state='visible', timeout=5000):
        def ready():
            if state == 'attached': return self.count() > 0
            if state == 'hidden': return not self.is_visible()
            if state == 'detached': return self.count() == 0
            return self.is_visible()
        self.page._wait(ready, timeout)

    def _native(self, timeout=5000):
        self.wait_for(state='attached', timeout=timeout)
        return self.page.tab.run_js(f'return ({self.expression})[0];')

    def inner_text(self, timeout=5000):
        self.wait_for(state='attached', timeout=timeout)
        return self.evaluate('n=>n.innerText||""')

    def text_content(self, timeout=5000):
        self.wait_for(state='attached', timeout=timeout)
        return self.evaluate('n=>n.textContent||""')

    def get_attribute(self, name):
        return self.evaluate('(n,key)=>n.getAttribute(key)', name)

    def input_value(self):
        return self.evaluate('n=>n.value')

    def click(self, timeout=5000):
        if not self._native(timeout).click(timeout=timeout / 1000):
            raise TimeoutError('Monitor element click did not complete')

    def fill(self, value, timeout=5000):
        self._native(timeout).input(value, clear=True)

    def press(self, key, timeout=5000):
        from DrissionPage.common import Keys
        self._native(timeout).input(({'Enter': Keys.ENTER, 'Tab': Keys.TAB}[key],))

    def select_option(self, value, timeout=5000):
        if not self._native(timeout).select.by_value(value, timeout=timeout / 1000):
            raise TimeoutError('Monitor option selection did not complete')

    def hover(self, timeout=5000):
        self._native(timeout).hover()


class Response:
    def __init__(self, url, status, method):
        self.url, self.status = url, int(status)
        self.request = SimpleNamespace(method=method)
        self.complete = threading.Event()
        self.error = None

    def finished(self):
        return self.error if self.complete.wait(15) else 'Response did not finish'


class MonitorPage(Locator):
    def __init__(self, tab, network):
        super().__init__(self)
        self.tab, self.network = tab, network
        self.listeners, self.requests, self.responses = {}, {}, {}
        self.document_response = None
        self.transport_error = False
        self.root_frame = tab.run_cdp('Page.getFrameTree')['frameTree']['frame']['id']
        # Intercept only document requests, without routing every resource or
        # disabling HTTP cache / service workers. TLS stays inside the proxy.
        # A paused navigation must not wait behind DrissionPage's document
        # callbacks: those callbacks can themselves wait for that request.
        # Keep Reddit's continuation on the independent event dispatcher.
        tab.driver.set_callback('Fetch.requestPaused', self._paused,
                                immediate=network.platform == 'reddit')
        tab.run_cdp('Fetch.enable', patterns=[{'urlPattern': '*', 'resourceType': 'Document', 'requestStage': 'Request'}])
        tab.driver.set_callback('Network.requestWillBeSent', self._request)
        tab.driver.set_callback('Network.responseReceived', self._response)
        tab.driver.set_callback('Network.loadingFinished', self._finished)
        tab.driver.set_callback('Network.loadingFailed', self._failed)
        tab.run_cdp('Network.enable')

    def _paused(self, **event):
        host = https_host(event['request']['url'])
        main = event.get('frameId') == self.root_frame
        allowed = host is not None and (not main or host in (self.network.platform + '.com', 'www.' + self.network.platform + '.com'))
        if not allowed:
            with self.network.lock:
                self.network.counts['blocked_requests'] += 1
        command = 'Fetch.continueRequest' if allowed else 'Fetch.failRequest'
        args = {} if allowed else {'errorReason': 'BlockedByClient'}
        self.respond_to_paused(command, requestId=event['requestId'], **args)

    def respond_to_paused(self, command, **args):
        try:
            self.tab.run_cdp(command, **args)
        except Exception as error:
            # Navigation/closing can cancel an interception already in the
            # event queue. Other failures stop collection instead of silently
            # disabling the navigation guard or killing its event thread.
            if type(error).__name__ == 'PageDisconnectedError' or 'Invalid InterceptionId' in str(error):
                return
            self.transport_error = True

    def _check_transport(self):
        if self.transport_error:
            raise RuntimeError('Monitor navigation guard failed; collection stopped')

    def _request(self, **event):
        if len(self.requests) > 2048:
            self.requests.clear()
        self.requests[event['requestId']] = event['request']['method']

    def _response(self, **event):
        raw = event['response']
        request_id = event['requestId']
        value = Response(raw['url'], raw['status'], self.requests.get(request_id, 'GET'))
        if event.get('type') == 'Document' and event.get('frameId') == self.root_frame:
            self.document_response = value
        if len(self.responses) > 2048:
            self.responses.clear()
        self.responses[request_id] = value
        for callback in tuple(self.listeners.get('response', ())):
            callback(value)

    def _finished(self, **event):
        value = self.responses.pop(event['requestId'], None)
        self.requests.pop(event['requestId'], None)
        if value: value.complete.set()

    def _failed(self, **event):
        value = self.responses.pop(event['requestId'], None)
        self.requests.pop(event['requestId'], None)
        if value:
            value.error = 'Network response failed'
            value.complete.set()

    @property
    def url(self):
        return self.tab.url

    def goto(self, url, *, wait_until='domcontentloaded', timeout=60000):
        self._check_transport()
        host = https_host(url)
        if host not in (self.network.platform + '.com', 'www.' + self.network.platform + '.com'):
            raise ValueError('Navigation outside selected platform')
        self.document_response = None
        previous_loader = self.tab.run_cdp('Page.getFrameTree')['frameTree']['frame'].get('loaderId')
        self.tab.get(url, show_errmsg=True, retry=0, timeout=timeout / 1000)
        # With non-stopping navigation, wait for the new document to commit;
        # the old page can still report readyState=complete just after get().
        self._wait(lambda: self.document_response is not None and
            self.tab.run_cdp('Page.getFrameTree')['frameTree']['frame'].get('loaderId') != previous_loader, timeout)
        self.wait_for_load_state(wait_until, timeout=timeout)
        return self.document_response

    def reload(self, **options):
        return self.goto(self.url, **options)

    def evaluate(self, script, arg=None):
        self._check_transport()
        return self.tab.run_js(f'const value=({script}); return typeof value==="function"?value(arguments[0]):value;', *((arg,) if arg is not None else ()))

    @staticmethod
    def _wait(predicate, timeout):
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            try:
                if predicate(): return
            except Exception as error:
                if type(error).__name__ not in ('ContextLostError', 'ElementLostError'):
                    raise
            time.sleep(0.1)
        raise TimeoutError('Monitor page condition timed out')

    def wait_for_function(self, script, *, arg=None, timeout=5000):
        self._wait(lambda: self.evaluate(script, arg), timeout)

    def wait_for_load_state(self, state='domcontentloaded', timeout=30000):
        self._wait(lambda: self.tab.run_cdp('Runtime.evaluate', expression='document.readyState',
            returnByValue=True).get('result', {}).get('value') in ('interactive', 'complete'), timeout)
        # DrissionPage refreshes its document object asynchronously after a
        # navigation. Do not hand callers an object from the previous context.
        self._wait(lambda: self.tab.run_js('return document.readyState;') in ('interactive', 'complete'), timeout)

    def wait_for_timeout(self, milliseconds):
        time.sleep(milliseconds / 1000)

    def is_closed(self):
        return not self.tab.states.is_alive

    def bring_to_front(self):
        self.tab.run_cdp('Page.bringToFront')

    def screenshot(self, *, path, type='jpeg', quality=75):
        options = {'format': type, 'captureBeyondViewport': False}
        if type != 'png': options['quality'] = quality
        raw = self.tab.run_cdp('Page.captureScreenshot', **options)
        Path(path).write_bytes(base64.b64decode(raw['data']))

    def on(self, event, callback):
        self.listeners.setdefault(event, []).append(callback)

    def remove_listener(self, event, callback):
        self.listeners[event].remove(callback)


def browser_executable():
    configured = os.environ.get('SKILL_FORGE_MONITOR_BROWSER_EXECUTABLE')
    if configured:
        if Path(configured).is_file(): return configured
        raise FileNotFoundError('Configured monitor browser does not exist')
    channel = os.environ.get('SKILL_FORGE_MONITOR_BROWSER_CHANNEL', 'chrome')
    name = 'msedge' if channel == 'msedge' else 'chrome'
    candidates = [shutil.which(name)]
    relative = 'Microsoft/Edge/Application/msedge.exe' if name == 'msedge' else 'Google/Chrome/Application/chrome.exe'
    candidates += [str(Path(os.environ.get(root, '')) / relative) for root in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')]
    candidates += [shutil.which('google-chrome'), shutil.which('chromium')]
    for candidate in candidates:
        if candidate and Path(candidate).is_file(): return candidate
    raise FileNotFoundError('Google Chrome is not installed')


@contextmanager
def open_monitor_browser(network, profile, *, manual):
    from DrissionPage import Chromium, ChromiumOptions
    browser = None
    with tempfile.TemporaryDirectory(prefix='monitor-browser-') as temporary:
        options = ChromiumOptions(read_file=False)
        options.set_browser_path(browser_executable())
        # Dedicated OS-assigned debugging port; never connect to a person's
        # default browser or another worker's debugging endpoint.
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            options.set_local_port(port.getsockname()[1])
        user_path = Path(profile) if profile is not None else Path(temporary) / 'profile'
        user_path.mkdir(parents=True, exist_ok=True)
        options.set_user_data_path(user_path)
        options.headless(not manual)
        # DrissionPage eager actively stops resources at DOM readiness. Keep
        # scripts loading so React filters/checkboxes can finish hydrating.
        options.set_load_mode('none')
        options.set_timeouts(base=5, page_load=60, script=10)
        options.set_argument('--lang=en-US')
        options.set_argument('--window-size=1440,1000')
        options.set_argument('--block-new-web-contents')
        transport = network.launch_options()
        options.set_proxy(transport['proxy']['server'])
        options.set_argument('--proxy-bypass-list', '<-loopback>')
        for argument in transport['args']:
            options.set_argument(argument)
        try:
            browser = Chromium(options)
            tab = browser.new_tab(url='about:blank')
            # All tabs in this dedicated directory belong to this worker.
            browser.close_tabs(tab.tab_id, others=True)
            yield MonitorPage(tab, network)
        finally:
            if browser is not None:
                browser.quit(timeout=5, force=True, del_data=False)
