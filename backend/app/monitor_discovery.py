"""Bounded public search, detail-verified brands, and reviewed watch imports."""
import csv
import io
import json
import os
import re
import time
from itertools import product
from contextlib import ExitStack
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from uuid import UUID, uuid4
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.competitor_monitor_models import MonitorDiscovery, MonitorTarget
from app.monitor_network import BrowserNetwork
from app.monitor_browser import open_monitor_browser
from app.monitor_collector import (CollectionError, embedded_product,
    human_challenge, product_url, wait_for_human, wait_product_page)
from app.monitor_engine import audit, next_due, now
from app.monitor_sessions import acquire_browser_session

ACTIVE = ('queued', 'running', 'waiting_for_verification')


class DiscoveryInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    brands: list[str] = Field(min_length=1, max_length=3)
    keywords: list[str] = Field(min_length=1, max_length=3)
    exclusions: list[str] = Field(default_factory=list, max_length=20)
    postal_code: str = Field(default='10001', pattern=r'^\d{5}$')
    max_pages: int = Field(default=3, ge=1, le=10)
    max_products: int = Field(default=60, ge=1, le=200)
    brand_stores: dict[str, str] = Field(default_factory=dict, max_length=3)

    @field_validator('brands', 'keywords', 'exclusions')
    @classmethod
    def clean_words(cls, values):
        words = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if any(len(v) > 100 for v in words): raise ValueError('每项最多100字。')
        return words

    @field_validator('brands')
    @classmethod
    def require_brand(cls, values):
        if not values: raise ValueError('请至少填写一个品牌。')
        return values

    @field_validator('keywords')
    @classmethod
    def require_keyword(cls, values):
        if not values: raise ValueError('请至少填写一个商品关键词，以便搜索后筛选品牌。')
        return values

    @model_validator(mode='after')
    def validate_stores(self):
        cleaned = {}
        for brand, url in self.brand_stores.items():
            brand = brand.strip()
            if brand not in self.brands:
                raise ValueError('品牌店铺必须对应本次填写的品牌。')
            cleaned[brand] = store_url(url)
        self.brand_stores = cleaned
        return self


class ImportInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    item_ids: list[str] = Field(min_length=1, max_length=200)
    daily_time: str = Field(default='09:30', pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')


class RelatedInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_target_id: UUID
    keywords: list[str] = Field(default_factory=list, max_length=2)
    max_pages: int = Field(default=1, ge=1, le=3)
    max_products: int = Field(default=20, ge=1, le=40)

    @field_validator('keywords')
    @classmethod
    def clean_keywords(cls, values):
        values = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if any(len(v) > 100 for v in values): raise ValueError('关键词每项最多100字。')
        return values


class ControlInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str = Field(pattern=r'^(continue|cancel)$')
    challenge_id: UUID | None = None


def normalized(value):
    return re.sub(r'[\W_]+', '', value.casefold())


def classify(row, settings):
    matched = bool(row['brand']) and normalized(row['brand']) in {normalized(v) for v in settings['brands']}
    excluded = any(v.casefold() in (row['title'] + ' ' + row['brand']).casefold() for v in settings['exclusions'])
    relevant = not settings['keywords'] or any(keyword_matches(row['title'], keyword) for keyword in settings['keywords'])
    return ('excluded' if excluded or row['brand'] and not matched or row['title'] and not relevant
        else 'matched' if matched and relevant else 'review')


def keyword_matches(title, keyword):
    # Whole words prevent e.g. "car" matching "carpet". Allow simple English
    # plurals and the common spelling "car port", without inventing synonyms.
    def tokens(value):
        value = re.sub(r'\bcar[\s-]+ports?\b', 'carport', value.casefold())
        return {word[:-1] if word.endswith('s') and not word.endswith(('ss', 'us')) else word
            for word in re.findall(r'[^\W_]+', value)}
    wanted = tokens(keyword)
    return bool(wanted) and wanted.issubset(tokens(title))


def classification_reason(row, settings):
    if any(v.casefold() in (row['title'] + ' ' + row['brand']).casefold() for v in settings['exclusions']):
        return '商品命中排除词。'
    if row['brand'] and normalized(row['brand']) not in {normalized(v) for v in settings['brands']}:
        return '详情页品牌与指定品牌不符。'
    if settings['keywords'] and row['title'] and not any(keyword_matches(row['title'], v) for v in settings['keywords']):
        return '详情标题不符合指定关键词，已排除；未用搜索排名代替相关性核实。'
    return '详情页品牌与标题关键词已核实。' if row['status'] == 'matched' else '商品品牌或标题资料不足，需人工确认。'


def search_url(brand, keyword, page):
    values = {'q': keyword, 'page': page}
    if brand: values['facet'] = 'brand:' + brand
    return 'https://www.walmart.com/search?' + urlencode(values)


def scoped_to_query(url, brand, keyword, *, require_brand=True):
    try: value = urlsplit(discovery_url(url))
    except ValueError: return False
    queries = parse_qs(value.query).get('q', [])
    expected = ' '.join(keyword.casefold().split())
    if not (value.path == '/search' and len(queries) == 1 and ' '.join(queries[0].casefold().split()) == expected):
        return False
    if not require_brand: return True
    brands = [part for facet in parse_qs(value.query).get('facet', []) for part in facet.split('||')
        if part.casefold().startswith('brand:')]
    return len(brands) == 1 and normalized(brands[0]) == normalized('brand:' + brand)


def homepage_search_field(page):
    fields = page.locator('header input[name="q"], header input[type="search"], '
        'header input[data-automation-id="search-input"], form[role="search"] input[name="q"], '
        'input[data-automation-id="search-input"]')
    visible = [field for field in fields.all() if field.is_visible()]
    return visible[0] if len(visible) == 1 else None


def wait_for_search_interactions(page):
    # Walmart server-renders controls before their React handlers are attached.
    # Native form submission alone does not prove the filter controls are ready.
    page.wait_for_function('''() => {const root=document.getElementById('__next');
        return !root||Object.keys(root).some(k=>k.startsWith('__reactContainer')||k==='_reactRootContainer')}''', timeout=20000)


class BrandFilterUnavailable(CollectionError):
    pass


def brand_filter_section(page):
    section = page.locator('[data-testid="expand-section-Brand"]').filter(visible=True)
    if section.count() == 1:
        # Current Walmart markup places the options beside the header div.
        return section.locator('..') if section.evaluate('n=>n.parentElement.tagName') == 'SECTION' else section
    buttons = page.get_by_role('button', name=re.compile(r'^Brand$', re.I)).filter(visible=True)
    return buttons.first.locator('..').locator('..') if buttons.count() == 1 else None


def brand_option(section, brand):
    # A complete label, optionally followed by a result count. No substring
    # guesses, and no brand links in product cards outside this facet section.
    for selector in ('label', '[role="checkbox"]', 'input[type="checkbox"]'):
        matches = []
        for node in section.locator(selector).all():
            if not node.is_visible(): continue
            texts = node.evaluate('''n=>{const c=n.control||n.querySelector('input[type="checkbox"]')||n;
                const value=c.value&&c.value!=='on'?c.value.replace(/^brand:/i,''):'';
                return [n.getAttribute('aria-label')||'',n.innerText||'',value,
                    ...Array.from(n.labels||[]).map(l=>l.innerText||'')]}''')
            if any(normalized(re.sub(r'\s*\([\d,]+\)\s*$', '', text.strip())) == normalized(brand) for text in texts):
                matches.append(node)
        if matches: return matches[0] if len(matches) == 1 else None
    return None


def select_brand_filter(page, brand, keyword, before_action, after_action):
    try: wait_for_search_interactions(page)
    except TimeoutError:
        raise BrandFilterUnavailable('关键词页交互脚本尚未加载完成，未抓取未筛选商品。')
    try: page.locator('[data-testid="expand-section-Brand"]').first.wait_for(timeout=12000)
    except TimeoutError: pass
    section = brand_filter_section(page)
    if section is None:
        raise BrandFilterUnavailable('关键词结果页未识别到左侧 Brand 筛选，未抓取未筛选商品。')
    buttons = section.get_by_role('button', name=re.compile(r'^Brand$', re.I)).filter(visible=True)
    if buttons.count() != 1:
        raise BrandFilterUnavailable('Brand 筛选入口不明确，未抓取未筛选商品。')
    if buttons.first.get_attribute('aria-expanded') != 'true':
        before_action(); buttons.first.click(timeout=5000); after_action()
        try:
            page.wait_for_function('''() => Array.from(document.querySelectorAll('button'))
                .some(n=>(n.getAttribute('aria-label')||n.innerText||'').trim()==='Brand'&&n.getAttribute('aria-expanded')==='true')''', timeout=12000)
        except TimeoutError:
            raise BrandFilterUnavailable('Brand 筛选未能展开，页面交互尚未就绪；未抓取未筛选商品。')
    option = brand_option(section, brand)
    if option is None:
        fields = section.locator('input[type="search"], input[placeholder*="brand" i], input[aria-label*="search" i]').filter(visible=True)
        if fields.count() == 1:
            before_action(); fields.first.fill(brand, timeout=5000); after_action()
        option = brand_option(section, brand)
    if option is None:
        more = section.get_by_text(re.compile(r'^(?:Show|See|View) (?:more|all)(?: brands)?(?:\s*\([\d,]+\))?$', re.I)).filter(visible=True)
        if more.count() == 1:
            before_action(); more.first.click(timeout=5000); after_action()
            dialogs = page.locator('[role="dialog"]').filter(visible=True)
            if dialogs.count() == 1 and re.search(r'\bbrand\b', dialogs.inner_text(), re.I): section = dialogs
        fields = section.locator('input[type="search"], input[placeholder*="brand" i], input[aria-label*="search" i]').filter(visible=True)
        if fields.count() == 1:
            before_action(); fields.first.fill(brand, timeout=5000); after_action()
        option = brand_option(section, brand)
    if option is None:
        raise BrandFilterUnavailable('Brand 筛选中未找到唯一的「' + brand + '」选项，未抓取未筛选商品。')
    checked = option.evaluate('''n=>{const c=n.control||n.querySelector('input[type="checkbox"],[role="checkbox"]')||n;
        return !!c.checked||c.getAttribute('aria-checked')==='true'}''')
    if not checked:
        before_action(); option.click(timeout=5000); after_action()
    if not scoped_to_query(page.url, brand, keyword):
        apply = section.get_by_role('button', name=re.compile(r'^(?:Apply|Show results|View results|Save)$', re.I)).filter(visible=True)
        if apply.count() == 1:
            before_action(); apply.first.click(timeout=5000); after_action()
    try:
        page.wait_for_function(r'''brand=>new URLSearchParams(location.search).getAll('facet')
            .flatMap(v=>v.split('||')).some(v=>v.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,'')===brand)''', arg=normalized('brand:' + brand), timeout=12000)
    except TimeoutError:
        raise BrandFilterUnavailable('品牌选项未成功应用到结果页，未抓取未筛选商品。')
    if not scoped_to_query(page.url, brand, keyword):
        raise BrandFilterUnavailable('筛选后的关键词或品牌范围不符，未抓取商品。')
    return page.url


def discovery_url(url):
    """Only public Walmart listing pages; no arbitrary destinations or actions."""
    value = urlsplit(url.strip())
    if (len(url) > 2000 or value.scheme != 'https' or value.hostname not in ('www.walmart.com', 'walmart.com')
            or value.username or value.password or value.port not in (None, 443)
            or not re.fullmatch(r'/(?:brand|shop)/[A-Za-z0-9._~%/-]+|/search', value.path)
            or re.search(r'%2f|%5c|%2e|[\\\x00-\x20]', url, re.I)
            or '..' in value.path):
        raise ValueError('请填写 Walmart 美国站的品牌店铺或品牌专区链接。')
    return urlunsplit(('https', 'www.walmart.com', value.path, value.query, ''))


def store_url(url):
    value = discovery_url(url)
    if urlsplit(value).path == '/search':
        raise ValueError('品牌店铺链接不能是全站搜索页。')
    return value


def next_listing_url(page):
    current=parse_qs(urlsplit(page.url).query).get('page',['1'])[0]
    try: desired=int(current)+1
    except ValueError: return None
    links=page.locator('a[href]').evaluate_all(r'''nodes=>nodes.filter(n=>{
        const visible=n.getClientRects().length>0&&getComputedStyle(n).visibility!=='hidden';
        const disabled=n.closest('[aria-disabled="true"], [disabled]');
        const label=(n.getAttribute('aria-label')||n.getAttribute('title')||n.textContent||'').trim();
        const next=/^next(?:\s+(?:page|results?))?\b/i.test(label)||n.rel==='next'||/nextpage/i.test(n.getAttribute('data-testid')||'');
        const pagination=!!n.closest('nav,[role="navigation"],[data-testid*="pagination" i],[aria-label*="pagination" i]');
        return visible&&!disabled&&(next||pagination||/^\d+$/.test(label)||/^page\s+\d+/i.test(label));
    }).map(n=>({href:n.href,explicit:n.rel==='next'||/^next\b/i.test(n.getAttribute('aria-label')||n.getAttribute('title')||n.textContent||'')||/nextpage/i.test(n.getAttribute('data-testid')||'')}))''')
    for link in sorted(links,key=lambda row:not row['explicit']):
        try: candidate=discovery_url(urljoin(page.url,link['href']))
        except ValueError: continue
        target=parse_qs(urlsplit(candidate).query).get('page',[])
        if target==[str(desired)] or link['explicit']:
            return candidate
    return None


def listing_end_confirmed(page):
    """A missing selector alone is not evidence of the final page."""
    return page.locator('nav, [role="navigation"], [data-testid*="pagination" i], [aria-label*="pagination" i]').evaluate_all(r'''nodes=>nodes.some(root=>
        Array.from(root.querySelectorAll('a,button,span')).some(n=>
            n.getClientRects().length>0&&getComputedStyle(n).visibility!=='hidden'&&
            /^next(?:\s+(?:page|results?))?$/i.test((n.getAttribute('aria-label')||n.textContent||'').trim())&&
            !!n.closest('[aria-disabled="true"],[disabled]')))''')


def read_search(page):
    """Only search result cards, never carousels or arbitrary page links."""
    cards = page.locator('[data-testid="item-stack"] [data-item-id], '
        '[data-testid="item-stack"] [data-testid="list-view"], '
        '[data-testid="search-result-gridview-item"], [data-testid="search-result-listview-item"], '
        'main [data-testid="product-grid"] [data-item-id]')
    raw = cards.evaluate_all('''nodes=>nodes.map(n=>({
      links:Array.from(n.querySelectorAll('a[href]')).map(a=>({url:a.href,title:a.innerText||a.getAttribute('aria-label')||''})),
      title:n.querySelector('[data-automation-id="product-title"]')?.textContent||'',
      image:n.querySelector('img')?.src||''
    }))''')
    rows = {}
    for card in raw:
        for link in card['links']:
            try: site, identifier, url = listing_product_url(link['url'])
            except ValueError: continue
            if site != 'walmart': continue
            rows.setdefault(identifier, {'item_id': identifier, 'url': url,
                'title': (card.get('title') or link.get('title') or '')[:500]})
    body = page.locator('main').inner_text(timeout=8000) if page.locator('main').count() else ''
    empty = bool(re.search(r'no results|couldn.t find|did not match any products|\b0 results\b', body, re.I))
    has_next = next_listing_url(page) is not None
    # Missing pagination does not prove inventory exhaustion.
    return list(rows.values()), has_next, empty


def listing_product_url(url):
    """Read the explicit product destination of a Walmart sponsored card.

    Never request the tracking URL or accept an arbitrary redirect parameter.
    """
    value = urlsplit(url)
    if value.path == '/sp/track':
        if (value.scheme != 'https' or value.hostname not in ('www.walmart.com', 'walmart.com')
                or value.username or value.password or value.port not in (None, 443)):
            raise ValueError('Invalid Walmart card')
        destinations = parse_qs(value.query).get('rd', [])
        if len(destinations) != 1:
            raise ValueError('Ambiguous Walmart card')
        url = destinations[0]
    result = product_url(url)
    if result[0] != 'walmart': raise ValueError('Not a Walmart product')
    return result


def read_search_page(page, checkpoint, on_challenge=None):
    """Read a bounded number of viewports, including lazily rendered cards."""
    found = {}
    for _ in range(12):
        checkpoint()
        if human_challenge(page):
            if on_challenge is None:
                raise CollectionError('商品列表加载时出现访问验证，需人工确认。')
            on_challenge()
        rows, more, empty = read_search(page)
        found.update((row['item_id'], row) for row in rows)
        at_bottom = page.evaluate('() => window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 8')
        if not rows or at_bottom:
            if at_bottom:
                page.wait_for_timeout(800)
                rows, more, empty = read_search(page)
                found.update((row['item_id'],row) for row in rows)
                if not page.evaluate('() => window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 8'):
                    continue
            return list(found.values()), more, empty
        page.evaluate('() => window.scrollBy(0, Math.max(400, window.innerHeight * 0.8))')
        page.wait_for_timeout(800)
    rows, more, empty = read_search(page)
    found.update((row['item_id'], row) for row in rows)
    if not more:
        # Pagination may sit below more than twelve viewports of lazy cards.
        # Only scroll; never synthesize a URL or drop the selected Brand.
        page.evaluate('() => window.scrollTo(0, document.documentElement.scrollHeight)')
        page.wait_for_timeout(1000)
        checkpoint()
        if human_challenge(page):
            if on_challenge is None: raise CollectionError('分页区加载时出现访问验证，需人工确认。')
            on_challenge()
        rows,more,empty=read_search(page)
        found.update((row['item_id'],row) for row in rows)
    return list(found.values()), more, empty


def read_detail(page, identifier):
    documents = []
    for text in page.locator('script#__NEXT_DATA__, script[type="application/ld+json"]').all_text_contents():
        if len(text) > 12 * 1024 * 1024: continue
        try:
            value = json.loads(text)
            documents.extend(value if isinstance(value, list) else [value])
        except ValueError: pass
    canonical = page.locator('link[rel="canonical"]').first
    try:
        site, actual, _ = product_url(urljoin(page.url, canonical.get_attribute('href') or '')) if canonical.count() else product_url(page.url)
    except ValueError: site, actual = '', ''
    if site != 'walmart' or actual != identifier: raise CollectionError('商品身份不符，未借用跳转后商品信息。')
    brand = ''
    for doc in documents:
        if not isinstance(doc, dict): continue
        data = doc
        for key in ('props', 'pageProps', 'initialData', 'data', 'product'):
            data = data.get(key) if isinstance(data, dict) else None
        if isinstance(data, dict) and str(data.get('usItemId', '')) == identifier:
            value = data.get('brand')
            brand = value.get('name', '') if isinstance(value, dict) else value or ''
        graph = doc.get('@graph', [doc])
        for node in graph if isinstance(graph, list) else []:
            if not isinstance(node, dict) or not embedded_product([node], 'walmart', identifier).get('source') and str(node.get('sku', '')) != identifier:
                continue
            value = node.get('brand')
            if value: brand = value.get('name', '') if isinstance(value, dict) else value
    if not brand:
        node = page.locator('main [itemprop="brand"], main a[data-testid="product-brand-link"], main a[link-identifier="brand"]')
        if node.count(): brand = node.first.inner_text(timeout=3000).strip()
    title_node = page.locator('h1').first
    title = title_node.inner_text(timeout=5000).strip() if title_node.count() else ''
    if not title: raise ValueError('未读取到商品详情标题。')
    structured = embedded_product(documents, 'walmart', identifier)
    from app.monitor_product_profile import complete_profile
    profile = complete_profile(page, 'walmart', structured)
    return {**profile, 'title': title[:1000], 'brand': str(brand or profile['brand'])[:150],
        'price': structured.get('price', ''), 'currency': structured.get('currency'),
        'image': next(iter(structured.get('images', [])), ''), 'images': structured.get('images', []),
        'gallery_complete': structured.get('gallery_complete', False), 'verified_at': now()}


def discover(settings, publish, control, destination, profile):
    if not settings.get('keywords') and settings.get('kind') != 'related':
        raise CollectionError('请填写商品关键词，再通过 Brand 筛选指定品牌。')
    manual = os.environ.get('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION') == '1'
    state = {'items': [], 'scans': [], 'pages_scanned': 0, 'stage': '启动 Chrome', 'delivery_context': {}, 'warnings': [], 'browser_driver': 'DrissionPage'}
    related = settings.get('kind') == 'related'
    if related:
        from app.monitor_related import queries
        plan = queries(settings['source_profile'], settings.get('keywords'))
        state['mode'] = 'related'
        if not settings['source_profile'].get('bullets'):
            state['warnings'].append('来源尚无五点/主要特征，本轮使用已有标题、品牌和图片；可补充采集后重新识别。')
    else:
        plan = [{'brand': brand, 'keyword': keyword, 'route': 'keyword_brand_filter'}
            for brand, keyword in product(settings['brands'], settings['keywords'])]
    deadline = time.monotonic() + 900
    seen = set()
    destination.mkdir(parents=True, exist_ok=True)

    def checkpoint():
        if control().get('action') == 'cancel': raise CollectionError('用户已停止发现，保留已发现结果。')
        if time.monotonic() > deadline: raise CollectionError('本次扫描达到15分钟上限，保留结果；可调整范围后再次发现。')

    with BrowserNetwork('walmart') as network, ExitStack() as browser_stack:
        original_publish = publish

        def publish(value, status):
            value['network'] = network.public_info()
            original_publish(value, status)

        page = browser_stack.enter_context(open_monitor_browser(network, profile, manual=manual))
        try:

            def verification(event, challenge=None):
                nonlocal deadline
                if event in ('waiting', 'still_waiting'):
                    if event == 'waiting':
                        state['verification_count'] = state.get('verification_count', 0) + 1
                    state['verification'] = {**state.get('verification', {}), **(challenge or {})}
                    publish(state, 'waiting_for_verification')
                elif event == 'poll':
                    if control().get('action') == 'cancel': return 'cancel'
                    value = control()
                    if value.get('challenge_id') == state.get('verification', {}).get('challenge_id'): return value.get('action')
                elif event == 'resumed':
                    state.pop('verification', None); publish(state, 'running')

            last_visit = 0.0

            def finish_visit(response=None, *, submitted=False):
                nonlocal deadline
                checkpoint()
                # Wait for search hydration, then check the access gate again.
                page.wait_for_timeout(1000)
                challenged = human_challenge(page)
                if challenged:
                    started = time.monotonic()
                    wait_for_human(page, destination, verification, enabled=manual)
                    deadline += time.monotonic() - started
                if not challenged and (response is None and not submitted or response is not None and response.status >= 400):
                    raise CollectionError('Walmart 页面访问失败：HTTP ' + str(response.status if response else '无响应'))
                if urlsplit(page.url).hostname not in ('www.walmart.com', 'walmart.com'):
                    raise CollectionError('页面跳转到非 Walmart 地址，已停止。')

            def pace_request():
                nonlocal last_visit
                checkpoint()
                # Fixed minimum interval limits server load; never rapid retries.
                delay = 2.0 - (time.monotonic() - last_visit)
                if delay > 0: page.wait_for_timeout(int(delay * 1000))
                checkpoint()
                last_visit = time.monotonic()

            def visit(url):
                pace_request()
                response = page.goto(url, wait_until='domcontentloaded', timeout=45000)
                finish_visit(response)

            def prepare_source(brand, keyword):
                nonlocal deadline
                state['stage'] = '搜索关键词 · ' + keyword
                publish(state, 'running')
                visit('https://www.walmart.com/')
                state['delivery_context'] = {'status': 'not_required',
                    'reason': 'Walmart 直接搜索，不设置或校验配送邮编。'}
                try: wait_for_search_interactions(page)
                except TimeoutError:
                    raise CollectionError('Walmart 首页搜索交互尚未加载完成，请稍后重试。')
                field = homepage_search_field(page)
                if field is None:
                    raise CollectionError('未识别到唯一可用的 Walmart 首页搜索框，未将此情况认定为零结果。')
                field.fill(keyword, timeout=5000)
                pace_request()
                field.press('Enter', timeout=15000)
                page.wait_for_load_state('domcontentloaded', timeout=15000)
                finish_visit(submitted=True)
                page.wait_for_function("() => location.pathname === '/search'", timeout=15000)
                if not scoped_to_query(page.url, brand, keyword, require_brand=False):
                    raise CollectionError('首页搜索未保留指定关键词，已停止。')
                if related:
                    return page.url, 'related_search', '由来源商品标题、主要特征及品牌组合搜索，同时保留不限定品牌的搜索。'
                state['stage'] = '左侧 Brand 筛选 · ' + brand
                publish(state, 'running')
                source = select_brand_filter(page, brand, keyword, pace_request, lambda: finish_visit(submitted=True))
                # Walmart can update the URL before replacing its old cards.
                # Load the actual selected URL once, so collection cannot read
                # the unfiltered keyword list left over during a SPA transition.
                visit(source)
                if not scoped_to_query(page.url, brand, keyword):
                    raise BrandFilterUnavailable('筛选页加载后丢失 Brand 品牌范围，未抓取商品。')
                return source, 'keyword_brand_filter', '先搜索关键词，再在左侧 Brand 中选择指定品牌，筛选生效后逐项核实商品详情。'

            for query in plan:
                brand, keyword = query['brand'], query['keyword']
                query_checked = 0
                query_budget = max(1, (settings['max_products'] + len(plan) - 1) // len(plan)) if related else settings['max_products']
                scan = {'brand': brand, 'keyword': keyword, 'pages': 0, 'reason': '', 'route': 'keyword_brand_filter'}
                state['scans'].append(scan)
                try:
                    source, scan['route'], scan['route_note'] = prepare_source(brand, keyword)
                except BrandFilterUnavailable as error:
                    scan['reason'] = scan['route_note'] = str(error)
                    state['warnings'].append(str(error)); publish(state, 'running')
                    continue
                page_sets = set()
                visited_sources = set()
                for number in range(1, settings['max_pages'] + 1):
                    path_label = '关键词＋Brand 筛选'
                    state['stage'] = f'{path_label} {brand} / {keyword or "全部关键词"} · 第 {number} 页'
                    publish(state, 'running')
                    if number > 1: visit(source)
                    if not scoped_to_query(page.url, brand, keyword, require_brand=not related):
                        scan['reason'] = '页面跳转后丢失关键词或 Brand 品牌筛选，已停止此组抓取。'
                        state['warnings'].append(scan['reason']); break
                    visited_sources.add(source)
                    try: page.locator('[data-testid="item-stack"], [data-testid="search-result-gridview-item"]').first.wait_for(timeout=12000)
                    except Exception: pass
                    candidates, has_next, empty = read_search_page(page, checkpoint, lambda: finish_visit(submitted=True))
                    next_source = next_listing_url(page) if has_next else None
                    end_confirmed=listing_end_confirmed(page) if not next_source else False
                    if next_source and not scoped_to_query(next_source, brand, keyword, require_brand=not related):
                        scan['reason'] = '下一页未保留关键词或 Brand 品牌筛选，已停止翻页。'
                        state['warnings'].append(scan['reason'])
                        next_source = None
                    if next_source in visited_sources:
                        scan['reason'] = '下一页指向已扫描页面，已停止重复访问。'
                        state['warnings'].append(scan['reason'])
                        next_source = None
                    state['pages_scanned'] += 1; scan['pages'] += 1
                    if not candidates:
                        scan['reason'] = '页面明确显示无搜索结果。' if empty else '未识别到商品列表，不能判断已扫描完整。'
                        if not empty: state['warnings'].append(scan['reason'])
                        break
                    signature = tuple(sorted(c['item_id'] for c in candidates))
                    if signature in page_sets:
                        scan['reason'] = '分页返回重复商品，停止此组扫描。'; state['warnings'].append(scan['reason']); break
                    page_sets.add(signature)
                    for candidate in candidates:
                        if related and query_checked >= query_budget: break
                        if related and settings['source_profile']['platform'] == 'walmart' and candidate['item_id'] == settings['source_profile']['item_id']:
                            continue
                        if candidate['item_id'] in seen:
                            previous = next((v for v in state['items'] if v['item_id'] == candidate['item_id']), None)
                            if previous and source not in previous['sources']: previous['sources'].append(source)
                            continue
                        if len(seen) >= settings['max_products']:
                            scan['reason'] = '达到商品核实数量上限。'; publish(state, 'partial'); return state, 'partial'
                        seen.add(candidate['item_id'])
                        query_checked += 1
                        state['stage'] = '核实品牌与关键词 · ' + candidate['item_id']; publish(state, 'running')
                        row = {**candidate, 'brand': '', 'image': '', 'price': '', 'status': 'unverified',
                            'reason': '', 'sources': [source], 'query_brand': brand, 'query_keyword': keyword}
                        state['items'].append(row)
                        try:
                            visit(candidate['url'])
                            if not wait_product_page(page, 'walmart', timeout=10000):
                                started = time.monotonic()
                                wait_for_human(page, destination, verification, enabled=manual)
                                deadline += time.monotonic() - started
                                if not wait_product_page(page, 'walmart', timeout=10000):
                                    raise CollectionError('详情页仍显示访问确认，已停止本次发现。')
                            row.update(read_detail(page, candidate['item_id']))
                            if related:
                                from app.monitor_related import compare_candidate
                                compare_candidate(settings['source_profile'], row, destination, checkpoint)
                            else:
                                row['status'] = classify(row, settings)
                                row['reason'] = classification_reason(row, settings)
                        except CollectionError:
                            raise
                        except Exception:
                            row['reason'] = '详情页读取未完成，保留候选，未认定品牌。'
                        publish(state, 'running')
                    if related and query_checked >= query_budget:
                        scan['reason'] = '已完成本搜索路径的核实预算，继续其他品牌/非品牌搜索。'
                        state['warnings'].append(scan['reason'])
                        break
                    if not next_source:
                        scan['reason'] = scan['reason'] or ('已到页面明确标记的末页。' if end_confirmed else '未识别到可用分页入口，不能确认已到末页；本组仅部分完成。')
                        if not end_confirmed: state['warnings'].append(scan['reason'])
                        break
                    source = next_source
                    if number == settings['max_pages']:
                        scan['reason'] = '达到每组分页上限，可能仍有更多商品。'; state['warnings'].append(scan['reason'])
            checkpoint()
            state['stage'] = '发现完成，请审核商品'
            return state, 'partial' if state['warnings'] else 'succeeded'
        finally:
            state['network'] = network.public_info()


def process_discovery(engine, directory, collector=discover, stop_event=None):
    with ExitStack() as session_stack:
        return _process_discovery(engine, directory, collector, stop_event, session_stack)


def _process_discovery(engine, directory, collector, stop_event, session_stack):
    with Session(engine) as session, session.begin():
        expired = list(session.scalars(select(MonitorDiscovery).where(MonitorDiscovery.status.in_(('running', 'waiting_for_verification')), MonitorDiscovery.lease_until < time.time())))
        for row in expired:
            row.status = 'partial'; row.active_owner = None; row.lease_until = None
            row.error = '采集进程已中断，保留已发现结果，请手动再次发现。'
        row = None
        for candidate in session.scalars(select(MonitorDiscovery).where(MonitorDiscovery.status == 'queued').order_by(MonitorDiscovery.created_at).with_for_update(skip_locked=True).limit(20)):
            browser_session = acquire_browser_session(directory, candidate.owner_id, 'walmart')
            if browser_session is not None:
                session_stack.callback(browser_session.release)
                row = candidate
                break
            result = json.loads(candidate.result)
            result['stage'] = '正在等待同账号的 Walmart 浏览器会话，未开始重复采集。'
            candidate.result = json.dumps(result, ensure_ascii=False)
            candidate.updated_at = now()
        if row is None: return False
        identifier, owner, settings = row.id, row.owner_id, json.loads(row.settings)
        claimed = session.execute(update(MonitorDiscovery).where(MonitorDiscovery.id == identifier, MonitorDiscovery.status == 'queued').values(status='running', lease_until=time.time() + 1200))
        if not claimed.rowcount: return False

    def publish(state, status):
        with Session(engine) as session, session.begin():
            row = session.get(MonitorDiscovery, identifier)
            old_verification = json.loads(row.result).get('verification')
            if row.status == 'waiting_for_verification' and status == 'running' and old_verification and not state.get('verification'):
                browser_session.mark_verified()
            state['browser_session'] = browser_session.public_info()
            row.result = json.dumps(state, ensure_ascii=False); row.status = status
            row.updated_at = now(); row.lease_until = time.time() + 1200

    def control():
        if stop_event and stop_event.is_set(): return {'action': 'cancel'}
        with Session(engine) as session: return json.loads(session.get(MonitorDiscovery, identifier).control)

    try:
        state, status = collector(settings, publish, control, directory / 'monitor-discovery' / identifier, browser_session.profile)
        if control().get('action') == 'cancel': status = 'cancelled'
        publish(state, status)
        error = ''
    except Exception as exc:
        with Session(engine) as session:
            state = json.loads(session.get(MonitorDiscovery, identifier).result)
        error = str(exc) if isinstance(exc, CollectionError) else f'品牌发现中断：{state.get("stage", "启动浏览器")}（{type(exc).__name__}）。已保留结果，请检查浏览器后手动再试。'
        status = 'cancelled' if control().get('action') == 'cancel' else 'partial' if state.get('items') else 'failed'
    with Session(engine) as session, session.begin():
        row = session.get(MonitorDiscovery, identifier)
        row.status = status; row.error = error; row.active_owner = None; row.lease_until = None; row.updated_at = now()
    return True


def build_discovery_router(engine, directory=None):
    router = APIRouter(prefix='/api/competitor-monitor/discoveries', tags=['monitor-discovery'])

    def load(session, identifier, owner, scope='mine'):
        from app.competitor_monitor import monitor_read
        query = select(MonitorDiscovery).where(MonitorDiscovery.id == str(identifier))
        if scope == 'mine': query = query.where(MonitorDiscovery.owner_id == owner)
        row = session.scalar(monitor_read(query, scope))
        if not row: raise HTTPException(404, '发现任务不存在。')
        return row

    def view(session, row, detail=True, viewer=None):
        result = json.loads(row.result)
        settings = json.loads(row.settings)
        result['item_count'] = len(result.get('items', []))
        if detail:
            existing = set(session.scalars(select(MonitorTarget.item_id).where(MonitorTarget.owner_id == row.owner_id, MonitorTarget.platform == 'walmart', MonitorTarget.archived.is_(False))))
            for item in result.get('items', []): item['already_monitored'] = item['item_id'] in existing
            if settings.get('kind') == 'related':
                from urllib.parse import urlencode
                from app.monitor_related import public_profile
                result['source_profile'] = public_profile(settings['source_profile'], 'mine' if viewer == row.owner_id else 'team')
                previous = {}
                from app.competitor_monitor import monitor_read
                for old in session.scalars(monitor_read(select(MonitorDiscovery).where(MonitorDiscovery.owner_id == row.owner_id,
                        MonitorDiscovery.id != row.id, MonitorDiscovery.created_at < row.created_at)
                        .order_by(MonitorDiscovery.created_at), 'mine' if viewer == row.owner_id else 'team')):
                    for item in json.loads(old.result).get('items', []):
                        previous.setdefault(item['item_id'], old.created_at)
                scope = 'mine' if viewer == row.owner_id else 'team'
                def preview(key): return '/api/competitor-monitor/discoveries/' + row.id + '/evidence?' + urlencode({'key': key, 'scope': scope})
                from app.competitor_monitor import _file_url
                for item in result.get('items', []):
                    item['first_seen_at'] = previous.get(item['item_id'], row.created_at)
                    item['newly_discovered'] = item['item_id'] not in previous and not item['already_monitored']
                    images = item.get('local_images', [])
                    if images: item['image'] = preview(images[0]['file'])
                    for match in item.get('similarity', {}).get('matches', []):
                        match['candidate_preview'] = preview(match['candidate_file'])
                        match['source_preview'] = _file_url(settings['source_target_id'], match['source_file'], scope)
                result['items'] = sorted(result.get('items', []), key=lambda item:
                    ({'high': 0, 'possible': 1, 'insufficient': 2}.get(item.get('similarity', {}).get('level'), 3),
                     -item.get('similarity', {}).get('text_overlap', 0)))
        else:
            result = {'item_count': result['item_count']}
        from app.database import UserAccount
        author = session.get(UserAccount, row.owner_id)
        if viewer is not None and viewer != row.owner_id:
            result.pop('browser_session', None)
            result.pop('verification', None)
        settings = {k: v for k, v in settings.items() if k != 'source_profile'}
        return {'id': row.id, 'status': row.status, 'settings': settings, 'result': result,
            'owner_id': row.owner_id, 'author': (author.display_name or author.username) if author else '历史账号',
            'can_manage': viewer is None or viewer == row.owner_id,
            'error': row.error, 'created_at': row.created_at, 'updated_at': row.updated_at}

    @router.get('/record-owners')
    def owners():
        from app.research_records import record_owners
        from app.competitor_monitor import monitor_read
        if engine is None: raise HTTPException(503, '请先配置数据库。')
        with Session(engine) as session:
            return record_owners(session, monitor_read(select(MonitorDiscovery.owner_id), 'team'))

    @router.get('')
    def history(request: Request, detail_id: UUID | None = None, scope: Literal['mine', 'team'] = 'mine', owner_id: str = '', source_target_id: UUID | None = None):
        from app.competitor_monitor import monitor_read
        if engine is None: raise HTTPException(503, '请先配置数据库。')
        with Session(engine) as session:
            query = select(MonitorDiscovery)
            if source_target_id:
                query = query.where(MonitorDiscovery.settings.contains('"kind": "related"'),
                    MonitorDiscovery.settings.contains('"source_target_id": "' + str(source_target_id) + '"'))
            else:
                query = query.where(~MonitorDiscovery.settings.contains('"kind": "related"'))
            if scope == 'mine': query = query.where(MonitorDiscovery.owner_id == request.state.image_owner)
            elif owner_id: query = query.where(MonitorDiscovery.owner_id == owner_id)
            rows = list(session.scalars(monitor_read(query.order_by(MonitorDiscovery.created_at.desc()).limit(30), scope)))
            current = str(detail_id) if detail_id else rows[0].id if rows else None
            return [view(session, row, row.id == current, request.state.image_owner) for row in rows]

    @router.post('', status_code=202)
    def create(body: DiscoveryInput, request: Request):
        if engine is None: raise HTTPException(503, '请先配置数据库。')
        owner = request.state.image_owner
        try:
            with Session(engine) as session, session.begin():
                if session.scalar(select(MonitorDiscovery.id).where(MonitorDiscovery.active_owner == owner)):
                    raise HTTPException(409, '你已有正在运行的品牌发现任务，请完成或停止后再创建。')
                row = MonitorDiscovery(id=str(uuid4()), owner_id=owner, active_owner=owner, status='queued',
                    settings=json.dumps(body.model_dump(), ensure_ascii=False), result='{}', control='{}', error='', created_at=now(), updated_at=now())
                session.add(row); session.flush(); return view(session, row)
        except IntegrityError: raise HTTPException(409, '已有发现任务在进行。') from None

    @router.post('/related', status_code=202)
    def create_related(body: RelatedInput, request: Request):
        from app.monitor_related import source_profile, queries
        if engine is None: raise HTTPException(503, '请先配置数据库。')
        owner = request.state.image_owner
        try:
            with Session(engine) as session, session.begin():
                target = session.scalar(select(MonitorTarget).where(MonitorTarget.id == str(body.source_target_id),
                    MonitorTarget.owner_id == owner, MonitorTarget.archived.is_(False)))
                if not target: raise HTTPException(404, '来源监控不存在。')
                source = source_profile(session, target)
                if not source: raise HTTPException(409, '请先完成一次商品采集，取得已核实的标题和商品图片。')
                if not queries(source, body.keywords): raise HTTPException(422, '无法从标题提取关键词，请填写英文商品关键词。')
                if session.scalar(select(MonitorDiscovery.id).where(MonitorDiscovery.active_owner == owner)):
                    raise HTTPException(409, '你已有链接发现任务，请完成或停止后再识别。')
                settings = {'kind': 'related', 'source_target_id': target.id, 'source_profile': source,
                    'keywords': body.keywords, 'brands': [source['brand']] if source['brand'] else [],
                    'exclusions': [], 'postal_code': json.loads(target.settings)['postal_code'],
                    'max_pages': body.max_pages, 'max_products': body.max_products}
                row = MonitorDiscovery(id=str(uuid4()), owner_id=owner, active_owner=owner, status='queued',
                    settings=json.dumps(settings, ensure_ascii=False), result='{}', control='{}', error='', created_at=now(), updated_at=now())
                session.add(row); session.flush(); audit(session, target, 'related_discovery', {'discovery_id': row.id, 'source_run_id': source['run_id']})
                return view(session, row, viewer=owner)
        except IntegrityError: raise HTTPException(409, '已有发现任务在进行。') from None

    @router.get('/{identifier}')
    def detail(identifier: UUID, request: Request, scope: Literal['mine', 'team'] = 'mine'):
        with Session(engine) as session: return view(session, load(session, identifier, request.state.image_owner, scope), viewer=request.state.image_owner)

    @router.get('/{identifier}/evidence')
    def evidence(identifier: UUID, request: Request, key: str, scope: Literal['mine', 'team'] = 'mine'):
        from app.creation_materials import preview_bytes
        with Session(engine) as session: row = load(session, identifier, request.state.image_owner, scope)
        if not directory or not re.fullmatch(r'candidate-\d{1,40}-\d{3}\.bin', key): raise HTTPException(404, '图片不存在。')
        path = directory / 'monitor-discovery' / row.id / key
        if not path.is_file(): raise HTTPException(410, '图片证据缺失，结果记录仍保留。')
        return Response(preview_bytes(path, False), media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=300', 'X-Content-Type-Options': 'nosniff'})

    @router.post('/{identifier}/control')
    def control(identifier: UUID, body: ControlInput, request: Request):
        with Session(engine) as session, session.begin():
            row = load(session, identifier, request.state.image_owner)
            if row.status not in ACTIVE: raise HTTPException(409, '任务已经结束。')
            challenge = json.loads(row.result).get('verification', {})
            if body.action == 'continue' and (row.status != 'waiting_for_verification' or str(body.challenge_id) != challenge.get('challenge_id')):
                raise HTTPException(409, '验证状态已改变，请刷新。')
            row.control = json.dumps(body.model_dump(mode='json'))
            if body.action == 'cancel' and row.status == 'queued': row.status = 'cancelled'; row.active_owner = None
            return view(session, row)

    @router.post('/{identifier}/import')
    def import_selected(identifier: UUID, body: ImportInput, request: Request):
        from app.competitor_monitor import TargetInput, settings_of
        with Session(engine) as session, session.begin():
            row = load(session, identifier, request.state.image_owner)
            # Serialise double submits of the same discovery on PostgreSQL.
            session.execute(update(MonitorDiscovery).where(MonitorDiscovery.id == row.id).values(updated_at=now()))
            if row.status in ACTIVE: raise HTTPException(409, '请先完成或停止发现，再选择加入监控。')
            items = {v['item_id']: v for v in json.loads(row.result).get('items', [])}
            selected = list(dict.fromkeys(body.item_ids))
            if any(i not in items or items[i]['status'] not in ('matched', 'review') or not items[i].get('verified_at') for i in selected):
                raise HTTPException(422, '只能选择已读取详情且未被排除的商品。')
            existing = set(session.scalars(select(MonitorTarget.item_id).where(MonitorTarget.owner_id == row.owner_id, MonitorTarget.platform == 'walmart', MonitorTarget.archived.is_(False))))
            created, skipped = [], []
            for item_id in selected:
                if item_id in existing: skipped.append(item_id); continue
                item = items[item_id]
                value = TargetInput(title=item['title'][:120] or item_id, url=item['url'], brand=item.get('brand', '')[:120],
                    postal_code=json.loads(row.settings)['postal_code'], daily_time=body.daily_time,
                    notes=('来自相关链接识别 ' if json.loads(row.settings).get('kind') == 'related' else '来自品牌链接发现 ') + row.id + '；搜索展示价仅供参考，需试运行。')
                target = MonitorTarget(id=str(uuid4()), owner_id=row.owner_id, title=value.title,
                    platform='walmart', item_id=item_id, url=value.url, settings=json.dumps(settings_of(value), ensure_ascii=False),
                    enabled=False, archived=False, revision=1, next_due=next_due(value.daily_time), created_at=now(), updated_at=now())
                session.add(target); session.flush(); audit(session, target, 'discovery_import', {'discovery_id': row.id,
                    'source_target_id': json.loads(row.settings).get('source_target_id')})
                created.append(target.id); existing.add(item_id)
            return {'created': created, 'skipped': skipped}

    @router.get('/{identifier}/export')
    def export(identifier: UUID, request: Request, scope: Literal['mine', 'team'] = 'mine'):
        with Session(engine) as session:
            row = load(session, identifier, request.state.image_owner, scope)
            stream = io.StringIO(); writer = csv.writer(stream)
            writer.writerow(['商品ID', '标题', '品牌', '展示价（不含运费）', '币种', '链接', '核实状态', '原因', '发现来源'])
            for item in json.loads(row.result).get('items', []):
                values = [item.get(k, '') for k in ('item_id', 'title', 'brand', 'price', 'currency', 'url', 'status', 'reason')]
                values.append(' | '.join(item.get('sources', [])))
                writer.writerow(["'" + str(v) if str(v).lstrip().startswith(('=', '+', '-', '@')) else str(v or '') for v in values])
            return Response(stream.getvalue().encode('utf-8-sig'), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="walmart-discovery.csv"'})
    return router
