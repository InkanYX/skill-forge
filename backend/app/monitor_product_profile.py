"""Product-scoped title/brand/features; never read recommendation cards."""
import re
from html import unescape
from html.parser import HTMLParser


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ('li', 'p', 'br', 'div'): self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('li', 'p', 'div'): self.parts.append('\n')

    def handle_data(self, data): self.parts.append(data)


def lines(value):
    if isinstance(value, list):
        return list(dict.fromkeys(line for item in value for line in lines(item)))[:20]
    if not isinstance(value, str): return []
    parser = _Text()
    parser.feed(value[:40000])
    return list(dict.fromkeys(re.sub(r'\s+', ' ', unescape(v)).strip(' •\t\r')[:2000]
        for v in ''.join(parser.parts).splitlines() if v.strip()))[:20]


def structured_profile(product, source):
    brand = product.get('brand') or ''
    if isinstance(brand, dict): brand = brand.get('name') or ''
    bullets = []
    for key in ('keyFeatures', 'shortDescription', 'longDescription', 'description'):
        bullets = lines(product.get(key))
        if bullets: break
    return {'brand': str(brand)[:150], 'product_title': str(product.get('name') or '')[:1000],
        'bullets': bullets, 'profile_source': source}


def complete_profile(page, platform, structured):
    result = {key: structured.get(key, default) for key, default in
        (('brand', ''), ('product_title', ''), ('bullets', []), ('profile_source', ''))}
    if not result['bullets']:
        selector = '#feature-bullets li .a-list-item' if platform == 'amazon' else (
            'main [data-testid="product-highlights"] li, main [data-testid="product-description"] li, '
            'main #product-description li, main [data-testid="product-features"] li')
        result['bullets'] = lines(page.locator(selector).all_text_contents())
        if result['bullets']: result['profile_source'] = 'product-detail-dom'
    if not result['brand']:
        selector = '#bylineInfo' if platform == 'amazon' else (
            'main [itemprop="brand"], main a[data-testid="product-brand-link"], main a[link-identifier="brand"]')
        node = page.locator(selector).first
        if node.count():
            brand = node.inner_text(timeout=2500).strip()
            brand = re.sub(r'^Visit the (.+) Store$|^Brand:\s*(.+)$', lambda m: m[1] or m[2], brand)
            result['brand'] = brand[:150]
    result['profile_version'] = 1
    return result
