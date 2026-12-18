"""Real DrissionPage homepage form submission with offline intercepted pages."""
import json
from html import escape
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest

from app import monitor_discovery as discovery
from test_monitor_discovery import BODY

STORE = 'https://www.walmart.com/brand/ozark-trail/123'
HOME = 'https://www.walmart.com/'
FORM = '<header><form action="/search"><input type="search" name="q" data-automation-id="search-input"></form></header>'


def test_saved_store_settings_remain_compatible_but_restrict_destinations():
    assert discovery.DiscoveryInput(**BODY).brand_stores == {}
    assert discovery.DiscoveryInput(**BODY, brand_stores={'Ozark Trail': STORE}).brand_stores
    for url in ('https://evil.test/brand/test', 'https://127.0.0.1/brand/test',
                'https://www.walmart.com/seller/123', discovery.search_url('Ozark Trail', '', 1)):
        with pytest.raises(ValueError):
            discovery.DiscoveryInput(**BODY, brand_stores={'Ozark Trail': url})


def listing(identifier='101', *, next_url=None):
    return ('<main><div data-testid="item-stack"><div data-item-id="'+identifier+'">'
        + f'<a href="https://www.walmart.com/ip/{identifier}">Ozark Trail canopy</a></div></div>'
        + (f'<a aria-label="Next Page" href="{next_url}">Next</a>' if next_url else '<nav aria-label="pagination"><button aria-label="Next Page" disabled>Next</button></nav>') + '</main>')


@pytest.fixture
def run_discovery(monkeypatch, tmp_path):
    from monitor_browser_fixture import fixture_browser
    from app import monitor_collector
    def unexpected_location(*args):
        raise AssertionError('Walmart discovery must not set a delivery location')
    monkeypatch.setattr(monitor_collector, '_location', unexpected_location)
    monkeypatch.delenv('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION', raising=False)
    visits = []

    def run(settings=None, html=None, details=None, home=FORM, filter_brand='Ozark Trail', filter_mode='instant'):
        @contextmanager
        def browser_driver(network, profile, *, manual):
            with fixture_browser(network, profile, manual=manual) as page:
                def fixture(route):
                    url = route.request.url
                    visits.append(url)
                    if urlsplit(url).path.startswith('/ip/'):
                        identifier = urlsplit(url).path.split('/')[-1]
                        brand, title = (details or {}).get(identifier, ('Ozark Trail', 'Ozark Trail canopy'))
                        doc = {'@type': 'Product', 'sku': identifier, 'brand': {'name': brand}}
                        body = f'<link rel="canonical" href="{url}"><h1>{title}</h1><script type="application/ld+json">{json.dumps(doc)}</script>'
                    elif urlsplit(url).path == '/':
                        body = home
                    else:
                        query = parse_qs(urlsplit(url).query)
                        body = html(url) if html else listing()
                        if not query.get('facet') and filter_brand is not None:
                            body = ('<aside><div data-testid="expand-section-Brand">'
                                '<button aria-expanded="false" onclick="this.setAttribute(\'aria-expanded\',\'true\');this.nextElementSibling.hidden=false">Brand</button>'
                                '<form action="/search" hidden>'
                                f'<input type="hidden" name="q" value="{escape(query.get("q", [""])[0], quote=True)}">'
                                + ('<button type="button" onclick="this.nextElementSibling.hidden=false">Show more</button>' if filter_mode == 'more' else '')
                                + ('<input type="search" placeholder="Search brands" oninput="this.nextElementSibling.hidden=false">' if filter_mode == 'search' else '')
                                + f'<label {"hidden" if filter_mode in ("more", "search") else ""}><input type="checkbox" name="facet" value="brand:{escape(filter_brand, quote=True)}" onchange="{"" if filter_mode == "apply" else "this.form.submit()"}">{escape(filter_brand)} (20)</label>'
                                + ('<button type="submit">Apply</button>' if filter_mode == 'apply' else '')
                                +
                                '</form></div></aside>') + body
                            if filter_mode == 'actual':
                                body = ('<aside><section><div data-testid="expand-section-Brand"><div>'
                                    '<button aria-expanded="false" onclick="this.setAttribute(\'aria-expanded\',\'true\');this.closest(\'section\').querySelector(\'form\').hidden=false">Brand</button>'
                                    '</div></div><form hidden>'
                                    f'<input type="hidden" name="q" value="{escape(query.get("q", [""])[0], quote=True)}">'
                                    f'<label><input type="checkbox" value="{escape(filter_brand, quote=True)}" onchange="location.href=\'/search?q=\'+encodeURIComponent(this.form.q.value)+\'&facet=\'+encodeURIComponent(\'brand:\'+this.value)">'
                                    f'<span>{escape(filter_brand)}</span><span>{escape(filter_brand)}, changing this filter will reload the page</span></label>'
                                    '</form></section></aside>') + listing()
                    route.fulfill(body=body, content_type='text/html')
                page.route('https://www.walmart.com/*', fixture)
                yield page
        monkeypatch.setattr(discovery, 'open_monitor_browser', browser_driver)
        value = discovery.DiscoveryInput(**(settings or BODY)).model_dump()
        return discovery.discover(value, lambda *args: None, lambda: {}, tmp_path/'evidence', tmp_path/'profile')
    return run, visits


def test_keyword_search_then_real_brand_checkbox_and_ignores_saved_store(run_discovery):
    run, visits = run_discovery
    result, status = run({**BODY, 'brand_stores': {'Ozark Trail': STORE}})
    assert status == 'succeeded'
    assert visits[0] == HOME and STORE not in visits
    searches = [url for url in visits if urlsplit(url).path == '/search']
    assert len(searches) == 3
    assert parse_qs(urlsplit(searches[0]).query) == {'q': ['canopy']}
    assert parse_qs(urlsplit(searches[1]).query) == {'q': ['canopy'], 'facet': ['brand:Ozark Trail']}
    assert result['scans'][0]['route'] == 'keyword_brand_filter'
    assert result['items'][0]['status'] == 'matched'
    assert result['delivery_context']['status'] == 'not_required'
    assert not any('邮编未确认' in value for value in result['warnings'])


@pytest.mark.parametrize('mode', ['more', 'search', 'apply', 'actual'])
def test_brand_filter_supports_more_search_and_explicit_apply(run_discovery, mode):
    run, _ = run_discovery
    result, status = run(filter_mode=mode)
    assert status == 'succeeded' and result['items'][0]['status'] == 'matched'


def test_detail_validation_excludes_other_brands_and_irrelevant_products(run_discovery):
    run, _ = run_discovery
    result, _ = run(html=lambda _: listing('101')+listing('102')+listing('103')+listing('104'), details={
        '102': ('Other Brand', 'Ozark Trail canopy'),
        '103': ('Ozark Trail', 'Folding chair'),
        '104': ('', 'canopy'),
    })
    assert [row['status'] for row in result['items']] == ['matched', 'excluded', 'excluded', 'review']
    assert '关键词' in result['items'][2]['reason']


def test_pagination_follows_actual_links_with_same_query(run_discovery):
    run, visits = run_discovery
    second = discovery.search_url('Ozark Trail', 'canopy', 2)
    result, _ = run(html=lambda url: listing('102') if url == second else listing(next_url=second))
    assert visits.count(HOME) == 1 and visits.count(second) == 1
    assert result['pages_scanned'] == 2
    assert {row['item_id'] for row in result['items']} == {'101', '102'}


@pytest.mark.parametrize('limit,expected_status', [(2, 'partial'), (3, 'succeeded')])
def test_numeric_pagination_reads_each_page_and_obeys_limit(run_discovery, limit, expected_status):
    run, visits = run_discovery
    def html(url):
        number = int(parse_qs(urlsplit(url).query).get('page', ['1'])[0])
        cards = listing(str(100 + number)).split('<nav')[0]
        links = ''.join(f'<a aria-label="Page {n}" href="{escape(discovery.search_url("Ozark Trail", "canopy", n), quote=True)}"><span>{n}</span></a>' for n in range(1, 4))
        end = '<button disabled aria-label="Next results">Next</button>' if number == 3 else ''
        return cards + '<nav aria-label="pagination">' + links + end + '</nav></main>'
    result, status = run({**BODY, 'max_pages': limit}, html=html)
    assert status == expected_status and result['pages_scanned'] == limit
    assert {row['item_id'] for row in result['items']} == {str(101+n) for n in range(limit)}
    assert not any('page=4' in url for url in visits)


def test_missing_pagination_is_partial_not_success(run_discovery):
    run, _ = run_discovery
    result, status = run(html=lambda _: listing().split('<nav')[0] + '</main>')
    assert status == 'partial' and result['pages_scanned'] == 1
    assert '不能确认已到末页' in result['scans'][0]['reason']


def test_delayed_next_results_link_is_read_after_scrolling(run_discovery):
    run, visits = run_discovery
    second = discovery.search_url('Ozark Trail', 'canopy', 2)
    def html(url):
        if url == second: return listing('102')
        return (listing().split('<nav')[0] + '<div style="height:1600px"></div>'
            + f'<nav id="pagination" hidden><a aria-label="next results" href="{escape(second, quote=True)}"><span>Next</span></a></nav>'
            + '<script>window.addEventListener("scroll",()=>{setTimeout(()=>document.getElementById("pagination").hidden=false,200)})</script></main>')
    result, status = run(html=html)
    assert status == 'succeeded' and result['pages_scanned'] == 2
    assert visits.count(second) == 1


@pytest.mark.parametrize('next_url', ['https://www.walmart.com/search?q=canopy&facet=brand%3AOzark+Trail',
    discovery.search_url('Ozark Trail', 'chair', 2), 'https://www.walmart.com/brand/ozark/123',
    'https://www.walmart.com/search?q=canopy&page=2'])
def test_pagination_cannot_repeat_or_change_query(run_discovery, next_url):
    run, visits = run_discovery
    result, status = run(html=lambda _: listing(next_url=next_url))
    assert status == 'partial' and result['pages_scanned'] == 1
    assert len([url for url in visits if urlsplit(url).path == '/search']) == 3


def test_each_keyword_is_submitted_and_duplicate_products_are_not_revisited(run_discovery):
    run, visits = run_discovery
    result, _ = run({**BODY, 'keywords': ['canopy', 'chair']})
    searches = [parse_qs(urlsplit(url).query)['q'][0] for url in visits if urlsplit(url).path == '/search']
    assert searches == ['canopy', 'canopy', 'canopy', 'chair', 'chair', 'chair']
    assert len(result['items']) == 1 and len(result['items'][0]['sources']) == 2
    assert sum('/ip/' in url for url in visits) == 1


def test_keyword_is_required_instead_of_silently_using_brand_search(run_discovery):
    run, visits = run_discovery
    with pytest.raises(ValueError): run({**BODY, 'keywords': []})
    assert not visits


@pytest.mark.parametrize('brand', ['Other Brand', 'Ozark Trail Home', None])
def test_missing_brand_filter_never_collects_unfiltered_candidates(run_discovery, brand):
    run, visits = run_discovery
    result, status = run(filter_brand=brand)
    assert status == 'partial' and not result['items']
    assert not any('/ip/' in url for url in visits)
    assert '未抓取' in result['scans'][0]['reason']


def test_missing_search_field_is_not_claimed_as_zero_results(run_discovery):
    run, visits = run_discovery
    with pytest.raises(discovery.CollectionError, match='搜索框'):
        run(home='<main><form><input type="search"></form></main>')
    assert [url for url in visits if not url.endswith('/favicon.ico')] == [HOME]


@pytest.mark.parametrize('content,status,reason', [
    ('<main><div data-testid="item-stack"></div>No results found</main>', 'succeeded', '明确显示'),
    ('<main><div data-testid="item-stack"></div>Loading</main>', 'partial', '未识别'),
])
def test_true_empty_and_unreadable_list_are_distinct(run_discovery, content, status, reason):
    run, _ = run_discovery
    result, actual = run(html=lambda _: content)
    assert actual == status and reason in result['scans'][0]['reason']
