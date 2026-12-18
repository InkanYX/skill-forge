"""Real DrissionPage regression checks using offline, intercepted responses."""
import re
import json
import time
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from app import monitor_browser as browser
from app.monitor_collector import human_challenge
from app.monitor_network import BrowserNetwork
from monitor_browser_fixture import fixture_browser
import test_monitor_collector_v5 as collector_cases
import test_monitor_size_postal as postal_cases


@pytest.fixture
def page(tmp_path):
    with BrowserNetwork('amazon') as network, fixture_browser(network, tmp_path/'profile') as page:
        yield page


@pytest.mark.parametrize('case', [
    collector_cases.test_count_attribute_does_not_hide_valid_text,
    collector_cases.test_walmart_scoped_next_data,
    collector_cases.test_delayed_asin_is_waited_for,
    collector_cases.test_resized_hero_keeps_scoped_gallery,
    postal_cases.test_size_controls_not_recommendations_and_unavailable_still_present,
    postal_cases.test_collapsed_options_do_not_prove_missing_size,
    postal_cases.test_options_without_asin_do_not_prove_missing_size,
    postal_cases.test_postal_already_correct,
    postal_cases.test_postal_save_completes_before_reload_without_us_in_country_list,
    postal_cases.test_postal_selects_us_when_required,
    postal_cases.test_postal_waits_for_server_when_dialog_ui_does_not_update,
], ids=lambda fn: fn.__name__)
def test_existing_readers_and_postal_on_drission(page, case):
    case(page)


@pytest.mark.parametrize('case', [collector_cases.test_child_navigation_waits_for_identity,
    collector_cases.test_http_failures_keep_explicit_child_reason])
def test_child_navigation_status_and_identity(page, tmp_path, case):
    case(page, tmp_path)


def test_walmart_role_text_parent_and_native_input(page):
    page.set_content('<main><section><h2>How you\'ll get this item</h2><p>Free shipping</p></section>'
        '<input aria-label="ZIP"><button aria-label="How do you want your items?">Address</button>'
        '<button onclick="document.querySelector(\'input\').value=\'saved\'">Save</button></main>')
    assert page.get_by_role('button', name=re.compile('how do you', re.I)).count() == 1
    assert 'Free shipping' in page.get_by_text(re.compile(r"^How you.ll get this item$", re.I)).first.locator('..').inner_text()
    page.locator('input').fill('10001')
    assert page.locator('input').input_value() == '10001'
    page.get_by_role('button', name=re.compile('^save$', re.I)).click()
    assert page.locator('input').input_value() == 'saved'


def test_navigation_keeps_async_filter_scripts_loading(page):
    def serve(route):
        if route.request.url.endswith('/filter.js'):
            time.sleep(.8)
            route.fulfill(body="document.querySelector('button').onclick=()=>document.querySelector('button').setAttribute('aria-expanded','true');window.filterReady=true;", content_type='application/javascript')
        else:
            route.fulfill(body='<button aria-expanded="false">Brand</button><script async src="/filter.js"></script>', content_type='text/html')
    page.route('https://www.amazon.com/*', serve)
    page.goto('https://www.amazon.com/search?q=canopy')
    page.wait_for_function('() => window.filterReady === true', timeout=5000)
    page.locator('button').click()
    assert page.locator('button').get_attribute('aria-expanded') == 'true'


def test_product_json_does_not_hide_visible_challenge(page, tmp_path):
    page.set_content('<h1>Product</h1><script id="__NEXT_DATA__" type="application/json">{}</script>'
        '<div id="px-captcha">Robot or human?</div>')
    assert human_challenge(page)
    page.screenshot(path=str(tmp_path/'proof.jpg'), type='jpeg', quality=60)
    assert (tmp_path/'proof.jpg').stat().st_size > 0


def test_profile_persists_without_copying_or_exporting_cookies(tmp_path):
    profile = tmp_path/'dedicated-profile'
    url = 'https://www.amazon.com/dp/B012345678'
    for first in (True, False):
        with BrowserNetwork('amazon') as network, fixture_browser(network, profile) as page:
            page.route(url, lambda route: route.fulfill(body='<h1>Product</h1>'))
            assert page.goto(url).status == 200
            if first:
                page.evaluate("()=>{localStorage.setItem('fixture','persisted');document.cookie='fixture=persisted; Max-Age=3600; Path=/; Secure'}")
            else:
                assert page.evaluate("()=>localStorage.getItem('fixture')") == 'persisted'
                assert page.evaluate("()=>document.cookie.includes('fixture=persisted')")


def test_navigation_guard_rejects_external_main_document():
    tab = MagicMock()
    tab.run_cdp.return_value = {'frameTree': {'frame': {'id': 'main'}}}
    with BrowserNetwork('walmart') as network:
        page = browser.MonitorPage(tab, network)
        page._paused(requestId='r', frameId='main', request={'url':'https://external.example/'})
        tab.run_cdp.assert_called_with('Fetch.failRequest', requestId='r', errorReason='BlockedByClient')
        page._paused(requestId='s', frameId='child', request={'url':'https://client.px-cloud.net/frame'})
        tab.run_cdp.assert_called_with('Fetch.continueRequest', requestId='s')
        page._paused(requestId='t', frameId='child', request={'url':'https://127.0.0.1/'})
        tab.run_cdp.assert_called_with('Fetch.failRequest', requestId='t', errorReason='BlockedByClient')
        assert network.public_info()['blocked_requests'] == 2


def test_browser_is_closed_when_adapter_initialization_fails(tmp_path, monkeypatch):
    import DrissionPage
    instance = MagicMock()
    monkeypatch.setattr(DrissionPage, 'Chromium', lambda options: instance)
    monkeypatch.setattr(browser, 'MonitorPage', MagicMock(side_effect=RuntimeError('setup failed')))
    with BrowserNetwork('walmart') as network, pytest.raises(RuntimeError, match='setup failed'):
        with browser.open_monitor_browser(network, tmp_path/'profile', manual=False):
            pass
    instance.quit.assert_called_once_with(timeout=5, force=True, del_data=False)


def test_temporary_profile_closes_cleanly():
    with BrowserNetwork('walmart') as network, browser.open_monitor_browser(network, None, manual=False) as page:
        assert not page.is_closed()


def test_full_walmart_collection_skips_postal_keeps_price_rating_and_gallery(tmp_path, monkeypatch):
    from app import monitor_collector
    from test_competitor_monitor import png
    url = 'https://www.walmart.com/ip/123'
    document = {'props': {'pageProps': {'initialData': {'data': {'product': {
        'usItemId':'123', 'sellerId':'WALMART_RETAIL', 'priceInfo':{'currentPrice':{'price':123.45,'currencyUnit':'USD'}},
        'imageInfo':{'allImages':[{'url':'https://i5.walmartimages.com/fixture.jpg'}]},
        'rating':{'averageRating':4.6,'numberOfReviews':300},
    }}}}}}
    body = ('<link rel="canonical" href="'+url+'"><main><h1>Fixture product</h1>'
        '<div data-testid="seller-name">Walmart</div>'
        '<div data-testid="fulfillment-shipping" aria-checked="true">Shipping</div>'
        '<div data-testid="shipping-fee">Free shipping</div></main>'
        '<script id="__NEXT_DATA__" type="application/json">'+json.dumps(document)+'</script>')
    @contextmanager
    def opened(network, profile, *, manual):
        with fixture_browser(network, profile, manual=manual) as page:
            page.route(url, lambda route: route.fulfill(body=body))
            yield page
    reader = MagicMock()
    reader.get.return_value = (png(), {}, '')
    monkeypatch.setattr(monitor_collector, 'open_monitor_browser', opened)
    monkeypatch.setattr(monitor_collector, 'PublicReader', lambda: reader)
    monkeypatch.delenv('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION', raising=False)
    result = monitor_collector.collect({'platform':'walmart','url':url,'item_id':'123',
        'postal_code':'10001','monitor_rating':True}, tmp_path/'evidence', session_profile=tmp_path/'profile')
    assert result['browser_driver'] == 'DrissionPage'
    assert result['identity_verified'] and result['context_verified']
    assert result['delivery_context']['status'] == 'not_required'
    assert not any('邮编' in warning for warning in result['warnings'])
    assert result['raw_price'] == '123.45' and result['shipping_fee']['cents'] == 0
    assert result['rating']['count'] == 300
    assert result['gallery_complete'] and len(result['images']) == 1
    reader.close.assert_called_once()


def test_walmart_location_never_reads_or_clicks_page():
    from app.monitor_collector import _location
    page = MagicMock()
    assert _location(page, 'walmart', '10001')['status'] == 'not_required'
    assert not page.mock_calls
