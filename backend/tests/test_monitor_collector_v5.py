"""Collection regressions: delayed identity, scoped counts and missing child evidence."""
import json
import time

import pytest
from playwright.sync_api import sync_playwright
from test_auth import accounts

from app.monitor_collector import amazon_image_identity, collect_variations, wait_product_page, page_product_data
from app.monitor_signals import count_value, read_signals, evaluate_variations

A = 'B012345678'
B = 'B012345679'
P = 'B012345670'


@pytest.fixture
def page():
    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True, channel='msedge')
        try:
            yield browser.new_page()
        finally:
            browser.close()


@pytest.mark.parametrize(('raw', 'expected'), [('(9)', 9), ('123 customer ratings', 123),
    ('1,234 global ratings', 1234), ('(1,234 reviews)', 1234), ('1.2K ratings', None),
    ('(12', None), ('12,34 ratings', None), ('-12', None)])
def test_exact_count(raw, expected):
    assert count_value(raw) == expected


def test_missing_count_is_not_a_count_change():
    from app.monitor_signals import evaluate_rating
    previous = {'value': 470, 'count': 1234, 'scope': P}
    observation = {'identity_verified': True, 'rating': {'value': 470, 'count': None, 'scope': P}}
    assert evaluate_rating({'monitor_rating': True}, observation, previous)['status'] == 'unchanged'
    observation['rating'].update(count=300, count_kind='review')
    assert evaluate_rating({'monitor_rating': True}, observation, previous)['status'] == 'unchanged'


def test_count_attribute_does_not_hide_valid_text(page):
    page.set_content('<span id="acrPopover" title="4.7 out of 5 stars"></span>'
        '<a id="acrCustomerReviewText" title="Customer reviews">(1,234)</a>'
        '<div id="recommendations"><span>99999 ratings</span></div>')
    rating = read_signals(page, 'amazon', A)['rating']
    assert rating['value'] == 470 and rating['count'] == 1234
    page.locator('#acrCustomerReviewText').evaluate('(node)=>node.textContent="1.2K ratings"')
    rating = read_signals(page, 'amazon', A)['rating']
    assert rating['count'] is None and rating['count_text'] == '1.2K ratings'
    assert rating['count_reason']


def test_walmart_scoped_next_data(page):
    data = {'props': {'pageProps': {'initialData': {'data': {'product': {
        'usItemId': '123', 'rating': {'averageRating': 4.6, 'numberOfReviews': 300}}}}}}}
    page.set_content('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + '</script>')
    rating = read_signals(page, 'walmart', '123')['rating']
    assert rating['value'] == 460 and rating['count'] == 300 and rating['count_kind'] == 'review'
    assert read_signals(page, 'walmart', '456')['rating']['count'] is None


def test_delayed_asin_is_waited_for(page):
    page.set_content('<h1 id="productTitle">Product title</h1><script>setTimeout(()=>{'
        'document.body.insertAdjacentHTML("beforeend",\'<input id="ASIN" value="' + A + '">\')},450)</script>')
    assert wait_product_page(page, 'amazon', identifier=A, timeout=2000)


def test_main_group_map_and_unread_child_are_not_split(page, tmp_path):
    page.goto('about:blank')
    snapshot = {'item_id': A, 'expected_children': [A, B, 'B099999999'], 'monitor_variations': True}
    rows = collect_variations(page, snapshot, {'parent': P, 'verified': True, 'children': [A, B]},
        identity=True, deadline=time.monotonic()-1, destination=tmp_path, verification=None, manual=False)
    assert rows[B]['parent'] == P and rows[B]['source_asin'] == A
    assert rows['B099999999']['verified'] is False and rows['B099999999']['reason']
    result = evaluate_variations(snapshot, {'variations': rows})
    assert result['status'] == 'unverified' and len(result['details']) == 3


def test_child_navigation_waits_for_identity(page, tmp_path):
    script = json.dumps({'dimensionToAsinMap': {'0': B}, 'parentAsin': P})
    page.route('https://www.amazon.com/dp/' + B, lambda route: route.fulfill(body=
        '<h1 id="productTitle">Child</h1><script>' + script + '</script><script>setTimeout(()=>{'
        'document.body.insertAdjacentHTML("beforeend",\'<input id="ASIN" value="' + B + '">\')},450)</script>'))
    rows = collect_variations(page, {'item_id': A, 'expected_children': [B]}, {}, identity=False,
        deadline=time.monotonic()+10, destination=tmp_path, verification=None, manual=False)
    assert rows[B]['verified'] and rows[B]['parent'] == P


def test_http_failures_keep_explicit_child_reason(page, tmp_path):
    page.route('https://www.amazon.com/dp/' + B, lambda route: route.fulfill(status=404, body='Unavailable'))
    rows = collect_variations(page, {'item_id': A, 'expected_children': [B]}, {}, identity=False,
        deadline=time.monotonic()+10, destination=tmp_path, verification=None, manual=False)
    assert not rows[B]['verified'] and '404' in rows[B]['reason']


def test_resized_hero_keeps_scoped_gallery(page):
    root = 'https://m.media-amazon.com/images/I/'
    assert amazon_image_identity(root+'abc._AC_SX679_.jpg') == amazon_image_identity(root+'abc.jpg')
    assert amazon_image_identity(root+'abc.jpg') != amazon_image_identity(root+'other.jpg')
    gallery = [{'hiRes': root+'abc.jpg'}, {'hiRes': root+'def.jpg'}]
    page.set_content('<img id="landingImage" src="' + root + 'abc._AC_SX679_.jpg">'
        '<div id="imageBlock"><script>var images={"colorImages":{"initial":' + json.dumps(gallery) + '}};</script></div>')
    value = page_product_data(page, 'amazon', A)
    assert value['gallery_complete'] and len(value['images']) == 2


def test_browser_profile_is_server_derived_and_account_isolated(accounts):
    from test_auth import member
    from test_competitor_monitor import create, queue, collector
    from app.monitor_engine import process_one
    client, _, engine, directory = accounts
    profiles = []
    def capture(snapshot, destination, session_profile=None):
        profiles.append(session_profile)
        return collector()(snapshot, destination)
    target = create(client)
    for _ in range(2):
        queue(client, target)
        assert process_one(engine, directory, collector=capture)
    other, _ = member(accounts, 'profile-other')
    other_target = create(other)
    queue(other, other_target)
    assert process_one(engine, directory, collector=capture)
    assert profiles[0] == profiles[1] and profiles[0] != profiles[2]
    assert profiles[0].is_relative_to(directory/'monitor-browser-sessions')
    assert 'competitor-monitor' not in profiles[0].parts
