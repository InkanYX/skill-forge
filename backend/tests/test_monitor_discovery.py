import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_auth import accounts, member
from test_monitor_collector_v5 import page
from app.competitor_monitor_models import MonitorDiscovery, MonitorTarget
from app.monitor_discovery import (DiscoveryInput, classify, read_search, read_detail,
    search_url, process_discovery)
from app.monitor_collector import CollectionError

BASE = '/api/competitor-monitor/discoveries'
BODY = {'brands': ['Ozark Trail'], 'keywords': ['canopy'], 'postal_code': '10001'}


def test_search_bounds_and_brand_filter():
    query = parse_qs(urlsplit(search_url('Brand & One', 'car port', 2)).query)
    assert query == {'q': ['car port'], 'facet': ['brand:Brand & One'], 'page': ['2']}
    for field, value in [('brands', [' ']), ('keywords', []), ('keywords', [' ']), ('max_pages', 11), ('max_products', 201), ('postal_code', '123')]:
        with pytest.raises(ValueError): DiscoveryInput(**{**BODY, field: value})
    settings = {**BODY, 'brands': ['Brand One', 'Brand Two'], 'exclusions': ['replacement']}
    assert classify({'brand': 'Brand-One', 'title': 'canopy tent'}, settings) == 'matched'
    assert classify({'brand': 'Brand Two', 'title': 'canopy tent'}, settings) == 'matched'
    assert classify({'brand': 'other', 'title': 'Brand One canopy'}, settings) == 'excluded'
    assert classify({'brand': 'Brand One', 'title': 'replacement canopy'}, settings) == 'excluded'
    assert classify({'brand': '', 'title': 'canopy'}, settings) == 'review'
    assert classify({'brand': 'Brand One', 'title': 'tent'}, settings) == 'excluded'


@pytest.mark.parametrize('title,keyword,expected', [
    ('Outdoor carports', 'carport', True), ('Outdoor car port', 'carport', True),
    ('Carpet cleaner', 'car', False), ('10x20 canopy-tent', 'canopy tent', True),
    ('canopy replacement', 'carport', False), ('Outdoor canopy', 'canopy tent', False),
])
def test_keyword_relevance_requires_whole_words(title, keyword, expected):
    from app.monitor_discovery import keyword_matches
    assert keyword_matches(title, keyword) == expected


def test_lazy_search_accumulates_cards_and_resumes_same_page_verification(monkeypatch):
    from app import monitor_discovery as module
    class Page:
        step = 0
        challenged = True
        def evaluate(self, script):
            if 'scrollBy' in script: self.step += 1
            else: return self.step >= 2
        def wait_for_timeout(self, value): pass
    page = Page()
    monkeypatch.setattr(module, 'human_challenge', lambda p: p.challenged)
    monkeypatch.setattr(module, 'read_search', lambda p: ([{'item_id': str(p.step)}], p.step == 2, False))
    resumed = []
    def resume():
        resumed.append(True)
        page.challenged = False
    rows, more, empty = module.read_search_page(page, lambda: None, resume)
    assert [row['item_id'] for row in rows] == ['0', '1', '2']
    assert more and not empty and resumed == [True]


def test_lazy_search_has_finite_scroll_limit(monkeypatch):
    from app import monitor_discovery as module
    from unittest.mock import MagicMock
    page = MagicMock()
    page.evaluate.return_value = False
    monkeypatch.setattr(module, 'human_challenge', lambda _: False)
    monkeypatch.setattr(module, 'read_search', lambda _: ([{'item_id': '1'}], False, False))
    assert module.read_search_page(page, lambda: None)[0] == [{'item_id': '1'}]
    assert page.wait_for_timeout.call_count == 13
    assert any('scrollTo' in call.args[0] for call in page.evaluate.call_args_list)


def test_search_is_scoped_and_deduplicated(page):
    page.set_content('''<base href="https://www.walmart.com/"><main><div data-testid="item-stack"><div data-item-id="123">
      <a href="https://www.walmart.com/ip/thing/123?x=1">Canopy</a><a href="https://www.walmart.com/ip/123">duplicate</a>
      <a href="https://evil.test/ip/999">bad</a></div></div>
      <div id="recommendations"><a href="https://www.walmart.com/ip/456">recommended</a></div>
      <a aria-label="Next Page" href="/search?page=2">Next</a></main>''')
    rows, more, empty = read_search(page)
    assert [v['item_id'] for v in rows] == ['123'] and more and not empty
    page.set_content('<main>No results found</main>')
    assert read_search(page) == ([], False, True)


@pytest.mark.parametrize('markup,confirmed', [
    ('<nav><button disabled aria-label="Next Page">Next</button></nav>', True),
    ('<nav><span aria-disabled="true"><a href="#" aria-label="Next results">Next</a></span></nav>', True),
    ('<nav><button hidden disabled aria-label="Next Page">Next</button></nav>', False),
    ('<nav><a aria-current="page">1</a></nav>', False),
    ('<nav><a href="/search?page=2">Next Page</a></nav>', False),
    ('<main>No pagination</main>', False),
])
def test_only_explicit_visible_end_marker_confirms_last_page(page, markup, confirmed):
    from app.monitor_discovery import listing_end_confirmed
    page.set_content(markup)
    assert listing_end_confirmed(page) is confirmed


def test_sponsored_result_destinations_are_validated_and_not_requested(page):
    page.set_content('''<main><div data-testid="item-stack">
      <div data-item-id="sponsored"><a href="https://www.walmart.com/sp/track?rd=https%3A%2F%2Fwww.walmart.com%2Fip%2F123">Canopy</a></div>
      <div data-item-id="bad"><a href="https://evil.test/sp/track?rd=https%3A%2F%2Fwww.walmart.com%2Fip%2F456">Bad</a></div>
      <div data-item-id="external"><a href="https://www.walmart.com/sp/track?rd=https%3A%2F%2Fevil.test%2Fip%2F789">Bad</a></div>
      </div><div id="recommendations"><a href="https://www.walmart.com/ip/999">Recommended</a></div></main>''')
    rows, _, empty = read_search(page)
    assert [(v['item_id'], v['url']) for v in rows] == [('123', 'https://www.walmart.com/ip/123')]
    assert not empty


def test_detail_brand_uses_identified_product_not_recommendation(page):
    page.set_content('''<link rel="canonical" href="https://www.walmart.com/ip/123"><h1>canopy tent</h1>
    <script id="__NEXT_DATA__">{"props":{"pageProps":{"initialData":{"data":{"product":{
    "usItemId":"123","brand":"Real Brand","priceInfo":{"currentPrice":{"price":12,"currencyUnit":"USD"}},
    "imageInfo":{"allImages":[{"url":"https://i5.walmartimages.com/real.jpg"}]}},
    "recommendations":[{"usItemId":"456","brand":"Fake Brand"}]}}}}}</script>''')
    value = read_detail(page, '123')
    assert value['brand'] == 'Real Brand' and value['price'] == '12'
    assert value['image'] == 'https://i5.walmartimages.com/real.jpg'
    with pytest.raises(CollectionError): read_detail(page, '999')


def fixture_collector(settings, publish, control, destination, profile):
    assert profile is not None
    assert profile.name == 'walmart' or profile.parent.name == 'monitor-discovery-sessions'
    state = {'pages_scanned': 1, 'items': [
        {'item_id': '123', 'url': 'https://www.walmart.com/ip/123', 'title': 'Ozark Trail canopy',
         'brand': 'Ozark Trail', 'status': 'matched', 'verified_at': '2026-12-10T00:00:00Z', 'sources': []},
        {'item_id': '456', 'url': 'https://www.walmart.com/ip/456', 'title': '=untrusted',
         'brand': '', 'status': 'unverified', 'sources': []}]}
    publish(state, 'running')
    return state, 'succeeded'


def test_private_discovery_persistent_import_dedup_and_export(accounts):
    admin, _, engine, directory = accounts
    alice, _ = member(accounts, 'discovery-alice')
    bob, _ = member(accounts, 'discovery-bob')
    response = alice.post(BASE, json=BODY)
    assert response.status_code == 202, response.text
    job = response.json(); path = BASE + '/' + job['id']
    assert alice.post(BASE, json=BODY).status_code == 409
    for other in (admin, bob):
        assert other.get(BASE).json() == []
        assert other.get(path).status_code == 404
        assert other.get(path + '/export').status_code == 404
        assert other.post(path + '/import', json={'item_ids': ['123']}).status_code == 404
    assert alice.post(path + '/import', json={'item_ids': ['123']}).status_code == 409
    assert process_discovery(engine, directory, fixture_collector)
    assert not process_discovery(engine, directory, fixture_collector)
    result = alice.get(path).json()
    assert result['status'] == 'succeeded' and len(result['result']['items']) == 2
    assert alice.post(path + '/import', json={'item_ids': ['456']}).status_code == 422
    imported = alice.post(path + '/import', json={'item_ids': ['123', '123']}).json()
    assert len(imported['created']) == 1 and not imported['skipped']
    again = alice.post(path + '/import', json={'item_ids': ['123']}).json()
    assert again == {'created': [], 'skipped': ['123']}
    assert alice.get(path).json()['result']['items'][0]['already_monitored']
    with Session(engine) as session:
        row = session.scalar(select(MonitorTarget).where(MonitorTarget.item_id == '123'))
        assert not row.enabled and json.loads(row.settings)['required_price'] is None
        assert json.loads(row.settings)['postal_code'] == '10001'
    exported = alice.get(path + '/export')
    assert exported.status_code == 200 and "'=untrusted" in exported.content.decode('utf-8-sig')


def test_cancel_stale_challenge_and_partial_preservation(accounts):
    client, _, engine, directory = accounts
    job = client.post(BASE, json=BODY).json(); path = BASE + '/' + job['id']
    assert client.post(path + '/control', json={'action': 'continue'}).status_code == 409
    assert client.post(path + '/control', json={'action': 'cancel'}).json()['status'] == 'cancelled'
    assert not process_discovery(engine, directory, fixture_collector)
    job = client.post(BASE, json=BODY).json(); path = BASE + '/' + job['id']

    def interrupted(settings, publish, control, destination, profile):
        state, _ = fixture_collector(settings, publish, control, destination, profile)
        publish({**state, 'verification': {'challenge_id': '11111111-1111-1111-1111-111111111111'}}, 'waiting_for_verification')
        assert client.post(path + '/control', json={'action': 'continue', 'challenge_id': '22222222-2222-2222-2222-222222222222'}).status_code == 409
        assert client.post(path + '/control', json={'action': 'cancel'}).status_code == 200
        raise CollectionError('用户已停止')

    assert process_discovery(engine, directory, interrupted)
    result = client.get(path).json()
    assert result['status'] == 'cancelled' and len(result['result']['items']) == 2
    assert len(client.post(path + '/import', json={'item_ids': ['123']}).json()['created']) == 1


def test_expired_discovery_is_not_automatically_resubmitted(accounts):
    client, _, engine, directory = accounts
    job = client.post(BASE, json=BODY).json()
    with Session(engine) as session, session.begin():
        row = session.get(MonitorDiscovery, job['id'])
        row.status = 'running'; row.lease_until = time.time() - 1
    assert not process_discovery(engine, directory, fixture_collector)
    assert client.get(BASE + '/' + job['id']).json()['status'] == 'partial'
    assert client.post(BASE, json=BODY).status_code == 202
