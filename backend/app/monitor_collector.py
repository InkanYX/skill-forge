"""Read-only Amazon US and Walmart US browser adapters; never bypass access blocks."""
import json
import os
import re
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from app.category_sources import PublicReader
from app.monitor_network import BrowserNetwork
from app.monitor_browser import open_monitor_browser
from app.monitor_images import features
from app.monitor_prices import read_shipping

ADAPTER_VERSION = 'public-product-drission-v8'
HOSTS = {
    'amazon': ('www.amazon.com','amazon.com','m.media-amazon.com','images-na.ssl-images-amazon.com'),
    'walmart': ('www.walmart.com','walmart.com','i5.walmartimages.com','i5.walmartimages.ca','static.walmartimages.com'),
}
IMAGE_HOSTS = {'amazon': {'m.media-amazon.com','images-na.ssl-images-amazon.com'},
    'walmart': {'i5.walmartimages.com','static.walmartimages.com'}}


class CollectionError(Exception):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def human_challenge(page):
    """Detect a challenge; never interact with its controls or solve its content."""
    text=page.locator('body').inner_text(timeout=10000)[:20000]
    if re.search(r'enter the characters you see|robot check|robot or human|verify (?:that )?you are (?:a )?human|press\s*(?:&|and)\s*hold|complete the captcha|真人验证|人机验证',text,re.I):
        return True
    # Amazon sometimes serves an HTTP 200 interstitial instead of a CAPTCHA.
    # It is still a human access gate, not an empty/broken product page.
    if re.search(r'click the button below to continue shopping',text,re.I) and not page.locator('#productTitle').count():
        return True
    return any(node.is_visible() for node in page.locator('#px-captcha, #captchacharacters, iframe[title*="captcha" i]').all())


def wait_for_human(page, destination, verification, *, enabled, seconds=600):
    if not enabled or verification is None:
        raise CollectionError('检测到真人验证，请在可见 Chrome 的本机模式中人工验证；未自动重试或绕过。')
    expires=time.time()+seconds
    challenge={'challenge_id':str(uuid4()),'expires_at':datetime.fromtimestamp(expires,timezone.utc).isoformat(),
        'message':'请在服务器电脑弹出的 Google Chrome 窗口中完成验证；若显示 Continue shopping，请手动点击。进入商品页后，再点击「我已完成验证，继续检查」。'}
    page.screenshot(path=str(destination/'page.jpg'),type='jpeg',quality=75)
    page.bring_to_front()
    verification('waiting',challenge)
    # The page and its cookies stay in this exact browser context. Only the human
    # operates challenge controls; the backend waits for an explicit confirmation.
    while time.time()<expires:
        if page.is_closed(): raise CollectionError('人工验证窗口已关闭，本次检查已结束。')
        action=verification('poll')
        if action=='cancel': raise CollectionError('用户取消了本次人工验证，未自动重试。')
        if action=='continue':
            if human_challenge(page):
                verification('still_waiting',{'message':'页面仍显示真人验证，请完成后再点击继续。'})
            else:
                verification('resumed')
                return
        page.wait_for_timeout(1000)
    raise CollectionError('等待人工验证已超过10分钟，本次检查已结束；可稍后手动发起新检查。')


def wait_product_page(page, platform, *, timeout=20000, identifier=None):
    """Wait for product identity or an access gate, including late redirects."""
    selector = '#productTitle' if platform == 'amazon' else 'h1'
    expires = time.monotonic() + timeout / 1000
    while time.monotonic() < expires:
        if human_challenge(page):
            return False
        node = page.locator(selector).first
        if node.count() and node.is_visible() and node.inner_text(timeout=2500).strip():
            identity = page.locator('input#ASIN').first if platform == 'amazon' and identifier else None
            if identity is None or identity.count() and identity.get_attribute('value') == identifier:
                return True
        page.wait_for_timeout(350)
    raise CollectionError('商品内容未加载：' + ('目标 ASIN 身份未出现或与链接不符；' if identifier else '页面未出现商品标题；') + '可能停在访问确认页、地区跳转或商品已不可用。', True)


def amazon_image_identity(url):
    """Compare the same CDN asset across image-size URL variants."""
    parsed = urlsplit(url or '')
    if parsed.hostname not in IMAGE_HOSTS['amazon']:
        return None
    return re.sub(r'\._[^/]+_\.(?=[a-zA-Z]+$)', '.', parsed.path)


def collect_variations(page, snapshot, main_variation, *, identity, deadline, destination, verification, manual):
    from app.monitor_signals import read_signals
    rows = {}
    expected = snapshot.get('expected_children', [])
    size_options = main_variation.get('size_options')
    if isinstance(size_options, dict):
        # The requested monitor now observes the product's actual size controls.
        # It does not depend on parent-ASIN visibility or visit every sibling.
        for child in expected:
            present = bool(identity and size_options.get('verified') and child in size_options.get('asins', []))
            rows[child] = {'asin': child, 'present': present, 'verified': present,
                'source': 'amazon-visible-size-options', 'url': page.url,
                'observed_at': datetime.now(timezone.utc).isoformat(),
                'reason': '' if present else '未在当前商品尺寸选项中读取到该子 ASIN。'}
        return rows
    if identity:
        rows[snapshot['item_id']] = {**main_variation, 'url': page.url,
            'observed_at': datetime.now(timezone.utc).isoformat()}
        # Only an explicit map containing this identified product is accepted.
        # Absence from the map never proves a split or an independent listing.
        if main_variation.get('verified') and main_variation.get('parent'):
            for child in expected:
                if child in main_variation.get('children', []) and child not in rows:
                    rows[child] = {'asin': child, 'parent': main_variation['parent'], 'verified': True,
                        'source': 'amazon-current-group-map', 'source_asin': snapshot['item_id'],
                        'url': page.url, 'observed_at': datetime.now(timezone.utc).isoformat()}
    for child in expected:
        if rows.get(child, {}).get('verified'):
            continue
        row = {'asin': child, 'verified': False, 'parent': None,
            'url': 'https://www.amazon.com/dp/' + child, 'observed_at': datetime.now(timezone.utc).isoformat()}
        rows[child] = row
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            row['reason'] = '本轮采集时间预算已用尽，尚未读取该子 ASIN。'
            continue
        try:
            response = page.goto(row['url'], wait_until='domcontentloaded', timeout=min(20000, max(1, int(remaining * 1000))))
            challenged = human_challenge(page)
            if response is None or response.status >= 400 and not challenged:
                row['reason'] = '子 ASIN 页面没有响应。' if response is None else '子 ASIN 返回 HTTP ' + str(response.status)
                continue
            if challenged or not wait_product_page(page, 'amazon', identifier=child,
                    timeout=min(20000, max(1, int((deadline-time.monotonic())*1000)))):
                started = time.monotonic()
                try:
                    wait_for_human(page, destination, verification, enabled=manual)
                finally:
                    deadline += time.monotonic() - started
                if not wait_product_page(page, 'amazon', identifier=child):
                    row['reason'] = '子 ASIN 页面仍显示人工访问确认。'
                    continue
            _, shown, _ = product_url(page.url)
            if shown != child:
                row['reason'] = '子 ASIN 已跳转到其他商品，不能借用其父体。'
                continue
            rows[child] = {**read_signals(page, 'amazon', child)['variation'],
                'url': page.url, 'observed_at': datetime.now(timezone.utc).isoformat()}
        except CollectionError as error:
            if manual and not error.retryable:
                raise
            row['reason'] = str(error)
        except Exception:
            row['reason'] = '子 ASIN 页面加载或身份校验超时，未读取到可靠父体关系。'
    return rows


def product_url(value):
    parsed = urlsplit(value.strip())
    if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None,443):
        raise ValueError('请输入标准 HTTPS 商品链接。')
    host = (parsed.hostname or '').lower()
    if host in ('www.amazon.com','amazon.com'):
        match = re.search(r'/(?:dp|gp/product)/([A-Za-z0-9]{10})(?:/|$)',parsed.path)
        if match:
            identifier = match[1].upper()
            return 'amazon', identifier, 'https://www.amazon.com/dp/'+identifier
    if host in ('www.walmart.com','walmart.com'):
        match = re.fullmatch(r'/ip/(?:[^/]+/)?(\d+)/?',parsed.path)
        if match:
            return 'walmart', match[1], 'https://www.walmart.com/ip/'+match[1]
    raise ValueError('首版支持亚马逊美国站 /dp/ASIN、/gp/product/ASIN 和 Walmart 美国站 /ip/商品ID 链接。')


def _text(page, selectors):
    for selector in selectors:
        node = page.locator(selector).first
        if node.count() and node.is_visible():
            text = node.inner_text(timeout=2500).strip()
            if text:
                return text
    return ''


def embedded_product(documents, platform, identifier):
    """Read only an identified product, never recursively harvest recommendation data."""
    candidates=[]
    for document in documents:
        if not isinstance(document,dict): continue
        if platform=='walmart':
            data=document
            for key in ('props','pageProps','initialData','data'):
                data=data.get(key) if isinstance(data,dict) else None
            product=data.get('product') if isinstance(data,dict) else None
            if isinstance(product,dict) and str(product.get('usItemId',''))==identifier:
                candidates.append(('walmart-initial-data',product))
        nodes=document.get('@graph',[document])
        if not isinstance(nodes,list): continue
        for node in nodes:
            if not isinstance(node,dict): continue
            kinds=node.get('@type',[])
            if 'Product' not in (kinds if isinstance(kinds,list) else [kinds]): continue
            identities=[str(node.get(key,'')) for key in ('sku','productID','asin')]
            for key in ('url','@id'):
                try:
                    site,item,_=product_url(str(node.get(key,'')))
                    if site==platform: identities.append(item)
                except ValueError: pass
            if identifier in identities: candidates.append(('json-ld',node))
    result={'images':[],'gallery_complete':False,'price':'','currency':None,'source':'','seller_id':''}
    for source,product in candidates:
        from app.monitor_product_profile import structured_profile
        profile = structured_profile(product, source)
        for key, value in profile.items():
            if value and not result.get(key): result[key] = value
        if source=='walmart-initial-data':
            info=product.get('priceInfo') or {}
            current=info.get('currentPrice') if isinstance(info,dict) else None
            current=current if isinstance(current,dict) else {}
            price=current.get('price');currency=current.get('currencyUnit')
            info=product.get('imageInfo') or {}
            gallery=info.get('allImages') if isinstance(info,dict) else None
        else:
            offers=product.get('offers') or {}
            if isinstance(offers,list): offers=offers[0] if len(offers)==1 else {}
            if not isinstance(offers,dict): offers={}
            # Aggregate/low/high prices and multiple offers are not current quotations.
            price=offers.get('price');currency=offers.get('priceCurrency')
            gallery=product.get('image')
        if price is not None and not result['price']:
            result.update(price=str(price),currency=currency,source=source,
                          seller_id=str(product.get('sellerId') or '') if source=='walmart-initial-data' else '')
        if isinstance(gallery,str): gallery=[gallery]
        if not isinstance(gallery,list): continue
        urls=[]
        for entry in gallery:
            url=entry.get('url') or entry.get('contentUrl') if isinstance(entry,dict) else entry
            if not isinstance(url,str): continue
            try:
                parsed=urlsplit(url)
                allowed=parsed.scheme=='https' and parsed.hostname in IMAGE_HOSTS[platform] and parsed.port in (None,443) and not parsed.username and not parsed.password
            except ValueError: allowed=False
            if allowed:
                if url not in urls: urls.append(url)
        if len(urls)>len(result['images']):
            result.update(images=urls,gallery_complete=source=='walmart-initial-data' and len(urls)==len(gallery),image_source=source)
    return result


def page_product_data(page,platform,identifier):
    documents=[]
    for text in page.locator('script#__NEXT_DATA__, script[type="application/ld+json"]').all_text_contents():
        if len(text)>12*1024*1024: continue
        try:
            value=json.loads(text)
            documents.extend(value if isinstance(value,list) else [value])
        except (ValueError,TypeError): continue
    result=embedded_product(documents,platform,identifier)
    if platform=='amazon':
        hero=page.locator('#landingImage, #imgBlkFront').first
        shown=(hero.get_attribute('data-old-hires') or hero.get_attribute('src')) if hero.count() else ''
        for text in page.locator('#imageBlock_feature_div script, #imageBlock script').all_text_contents():
            if len(text)>2*1024*1024 or 'colorImages' not in text: continue
            match=re.search(r'''["']initial["']\s*:\s*(\[)''',text)
            if not match: continue
            try: entries,_=json.JSONDecoder().raw_decode(text[match.start(1):])
            except ValueError: continue
            if not isinstance(entries,list) or not entries: continue
            urls=[entry.get('hiRes') or entry.get('large') for entry in entries if isinstance(entry,dict)]
            # Initial color galleries must contain the actual current hero.
            if not shown or not any(isinstance(url,str) and amazon_image_identity(url)==amazon_image_identity(shown) and amazon_image_identity(shown) for url in urls): continue
            checked=embedded_product([{'@type':'Product','sku':identifier,'image':urls}],platform,identifier)
            if len(checked['images'])==len(entries):
                result.update(images=checked['images'],gallery_complete=True,image_source='amazon-current-color-images')
                break
    return result


def read_product(page, platform):
    """Parse only product/offer/gallery containers; no recommendation prices."""
    if platform == 'amazon':
        asin = page.locator('input#ASIN').first
        identifier = asin.get_attribute('value') if asin.count() else ''
        title = _text(page, ['#productTitle'])
        price = _text(page, ['#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen',
            '#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen', '#priceblock_ourprice', '#priceblock_dealprice'])
        # Amazon deliberately hides the accessible exact amount visually.
        if not price:
            for selector in ['#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen','#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen']:
                node=page.locator(selector).first
                if node.count(): price=node.text_content(timeout=2500).strip();break
        seller = _text(page, ['#sellerProfileTriggerId','#sellerProfileTriggerId_feature_div a', '#merchantInfoFeature_feature_div','#merchant-info'])
        seller_id = ''
        for href in page.locator('#sellerProfileTriggerId, #sellerProfileTriggerId_feature_div a[href*="seller="]').evaluate_all('(nodes)=>nodes.map(n=>n.href||"")'):
            seller_id = parse_qs(urlsplit(href).query).get('seller',[''])[0] or seller_id
        if seller.strip() in ('Amazon.com','Amazon'):
            seller_id = 'AMAZON_RETAIL'
        postal = _text(page, ['#glow-ingress-line2'])
        gallery = page.locator('#altImages li.imageThumbnail:not(.videoThumbnail)')
        hero = '#landingImage, #imgBlkFront'
        unavailable = _text(page, ['#availability'])
        shipping = bool(_text(page,['#mir-layout-DELIVERY_BLOCK', '#deliveryBlockMessage']))
        currency = 'USD' if '$' in price else None
    else:
        title = _text(page, ['h1[itemprop=name]','h1'])
        canonical = page.locator('link[rel=canonical]').first
        identity_url = canonical.get_attribute('href') if canonical.count() else ''
        try: _,identifier,_=product_url(identity_url)
        except ValueError: identifier=''
        price = _text(page, ['[data-testid=price-wrap] [itemprop=price]', '[itemprop=price]', '[data-automation-id=product-price]'])
        if not price:
            node=page.locator('[data-testid=price-wrap] [itemprop=price], main [itemprop=price]').first
            if node.count(): price=node.get_attribute('content') or node.text_content(timeout=2500).strip()
        seller = _text(page, ['[data-testid=seller-name]','[data-testid=sold-and-shipped-by]'])
        seller_id = ''
        for href in page.locator('main a[href*="/seller/"]').evaluate_all('(nodes)=>nodes.map(n=>n.href||"")'):
            match = re.search(r'/seller/([^/?]+)',href)
            if match: seller_id=match[1];break
        if seller in ('Walmart.com','Walmart'):
            seller_id='WALMART_RETAIL'
        postal = _text(page, ['[data-testid=fulfillment-address]','[data-testid=location-address]', '[data-automation-id=location-banner]', '[data-testid="address-button"]','[data-testid="fulfillment-location"]'])
        gallery = page.locator('main button[aria-label*="thumbnail" i], main [data-testid=image-thumbnail], main [data-testid="vertical-carousel-container"] button[aria-label*="image" i]')
        hero = 'main img[data-testid=hero-image], main img[data-seo-id=hero-image], main img[itemprop=image]'
        unavailable = _text(page, ['[data-testid=out-of-stock]'])
        shipping = bool(_text(page,['[data-testid=fulfillment-shipping] [aria-checked=true]', '[data-testid=fulfillment-shipping][aria-checked=true]', 'button[aria-pressed=true][aria-label*="shipping" i]']))
        currency_node=page.locator('[itemprop=priceCurrency]').first
        currency=(currency_node.get_attribute('content') if currency_node.count() else None) or ('USD' if '$' in price else None)
    structured=page_product_data(page,platform,identifier) if identifier else {'images':[],'gallery_complete':False}
    # The visible quotation wins if structured data disagrees. Never mix its amount
    # with another offer's currency; the DOM still identifies seller and context.
    price_source='dom'
    if not price and structured.get('price') and structured.get('currency')=='USD' and seller_id and structured.get('seller_id')==seller_id:
        price=structured['price'];currency='USD'
        price_source=structured['source']
    shipping_fee=read_shipping(page,platform)
    return {'item_id':identifier, 'title':title, 'raw_price':price, 'seller':seller, 'seller_id':seller_id,
        'postal_text':postal, 'shipping_verified':shipping,'currency':currency, 'unavailable':bool(re.search(r'currently unavailable|out of stock',unavailable,re.I)),
        'gallery':gallery, 'hero_selector':hero,'structured':structured,'price_source':price_source,'shipping_fee':shipping_fee}


def _location(page, platform, postal):
    """Changing delivery context is a read preference, never an order/cart action."""
    if platform == 'walmart':
        return {'expected_postal': '', 'status': 'not_required', 'actual_text': '',
            'reason': 'Walmart 使用当前页面地区，不设置或校验配送邮编。'}
    selectors = ['#glow-ingress-line2', '#contextualIngressPtLabel_deliveryShortLine'] if platform == 'amazon' else [
        '[data-testid=fulfillment-address]', '[data-testid=location-address]', '[data-automation-id=location-banner]',
        '[data-testid="address-button"]', '[data-testid="fulfillment-location"]']
    matches = lambda text: bool(re.search(r'(?<!\d)' + re.escape(postal) + r'(?!\d)', text))
    result = {'expected_postal': postal, 'before': _text(page, selectors), 'status': 'unverified', 'stage': '读取当前地区'}
    if matches(result['before']):
        return {**result, 'status': 'verified', 'actual_text': result['before'], 'reason': ''}
    try:
        if platform == 'amazon':
            result['stage'] = '打开配送地址设置'
            field = page.locator('#GLUXZipUpdateInput')
            if not field.is_visible():
                page.locator('#nav-global-location-popover-link, #contextualIngressPtLabel_deliveryShortLine').first.click(timeout=6000)
            result['stage'] = '选择美国配送地区'
            country = page.locator('select#GLUXCountryList, select#GLUXCountryListDropdown').first
            # An international session may initially hide the US ZIP controls.
            page.locator('#GLUXZipUpdateInput, select#GLUXCountryList, select#GLUXCountryListDropdown').first.wait_for(state='attached', timeout=8000)
            # Some dialogs list only destinations outside the US. Their US ZIP
            # form is already separate; selecting a nonexistent US option stalls.
            if country.count() and country.locator('option[value="US"]').count() and country.input_value() != 'US':
                country.select_option('US', timeout=5000)
            result['stage'] = '填写目标邮编'
            field.wait_for(state='visible', timeout=8000)
            field.fill(postal, timeout=4000)
            field.press('Tab', timeout=2000)
            result['stage'] = '提交邮编并等待保存'
            # Do not reload while the address-change AJAX request is in flight.
            saved = '''(zip)=>{
                const header=Array.from(document.querySelectorAll('#glow-ingress-line2')).some(n=>n.textContent.includes(zip));
                const confirm=Array.from(document.querySelectorAll('#GLUXZipConfirmationSection, #GLUXConfirmClose')).some(n=>n.getClientRects().length>0);
                return header || confirm;
            }'''
            acknowledgements = []
            def address_response(response):
                parsed = urlsplit(response.url)
                if parsed.hostname in ('www.amazon.com', 'amazon.com') and parsed.path.endswith('/glow/address-change') and response.request.method == 'POST':
                    acknowledgements.append(response)
            page.on('response', address_response)
            server_saved = False
            try:
                completed = False
                for submission in range(2):
                    # Repeat the same idempotent preference only once if the
                    # lazily loaded dialog did not handle the initial click.
                    page.locator('#GLUXZipUpdate input, #GLUXZipUpdate button, #GLUXZipUpdate .a-button-text').filter(visible=True).first.click(timeout=5000)
                    expires = time.monotonic() + (5 if submission == 0 else 12)
                    while time.monotonic() < expires:
                        if page.evaluate(saved, postal):
                            completed = True
                            break
                        if acknowledgements:
                            response = acknowledgements[-1]
                            if response.status != 200 or response.finished():
                                raise CollectionError('配送地址保存请求没有成功完成。')
                            server_saved = completed = True
                            break
                        page.wait_for_timeout(250)
                    if completed:
                        break
                if not completed:
                    raise CollectionError('地址组件未确认邮编提交结果。')
            finally:
                page.remove_listener('response', address_response)
            result['stage'] = '确认配送地址'
            confirm = page.locator('#GLUXConfirmClose input, #GLUXConfirmClose button, #GLUXConfirmClose, #GLUXConfirmClose-announce').filter(visible=True).first
            if confirm.count():
                confirm.click(timeout=4000)
            else:
                dialog = page.locator('.a-popover[aria-hidden="false"], [role="dialog"]').filter(visible=True).first
                done = dialog.get_by_role('button', name=re.compile(r'^Done$', re.I))
                if done.count():
                    done.first.click(timeout=4000)
            if not server_saved:
                page.wait_for_function('''(zip)=>Array.from(document.querySelectorAll('#glow-ingress-line2, #contextualIngressPtLabel_deliveryShortLine')).some(n=>n.textContent.includes(zip))''', arg=postal, timeout=10000)
            result['stage'] = '刷新并核实配送地址已保留'
            page.reload(wait_until='domcontentloaded',timeout=30000)
            page.wait_for_function('''(zip)=>Array.from(document.querySelectorAll('#glow-ingress-line2, #contextualIngressPtLabel_deliveryShortLine')).some(n=>n.textContent.includes(zip))''', arg=postal, timeout=8000)
        result['actual_text'] = _text(page, selectors)
        result['status'] = 'verified' if matches(result['actual_text']) else 'unverified'
        result['reason'] = '' if result['status'] == 'verified' else '提交后的配送地址与目标邮编不符。'
    except Exception as error:
        result.update(actual_text=_text(page, selectors), reason=result['stage']+'未完成（'+type(error).__name__+'）；未使用目标邮编下的报价。')
    return result


def collect(snapshot, destination, verification=None, session_profile=None):
    platform=snapshot['platform']
    manual=os.environ.get('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION')=='1'
    deadline=time.monotonic()+420
    destination.mkdir(parents=True,exist_ok=True)
    stage='启动浏览器'
    with BrowserNetwork(platform) as network, ExitStack() as browser_stack:
        try:
            page=browser_stack.enter_context(open_monitor_browser(network, session_profile, manual=manual))
        except Exception:
            raise CollectionError('监控浏览器无法启动，请检查 Google Chrome 安装及专用会话是否被其他采集进程占用；如需使用其他浏览器，请设置 SKILL_FORGE_MONITOR_BROWSER_CHANNEL。') from None
        try:
            stage='打开商品页'
            response=page.goto(snapshot['url'],wait_until='domcontentloaded',timeout=60000)
            challenged=human_challenge(page)
            if challenged:
                started=time.monotonic()
                wait_for_human(page,destination,verification,enabled=manual)
                deadline+=time.monotonic()-started
            if response is None or response.status in (401,403) and not challenged:
                raise CollectionError('平台拒绝访问，需要人工处理；未尝试绕过访问限制。')
            if response.status >= 400 and not challenged:
                raise CollectionError('商品页返回 HTTP '+str(response.status),response.status in (408,429,500,502,503,504))
            text=page.locator('body').inner_text(timeout=10000)[:16000]
            if re.search(r'access denied|unusual traffic',text,re.I):
                page.screenshot(path=str(destination/'page.jpg'),type='jpeg',quality=75)
                raise CollectionError('检测到验证码或访问限制，请人工检查；没有自动绕过。')
            stage='等待商品内容'
            if not wait_product_page(page,platform):
                started=time.monotonic()
                wait_for_human(page,destination,verification,enabled=manual)
                deadline+=time.monotonic()-started
                if not wait_product_page(page,platform):
                    raise CollectionError('商品页仍显示访问确认，请完成人工验证后重新检查。')
            try:
                redirected_platform,_,_=product_url(page.url)
            except ValueError:
                raise CollectionError('页面没有进入标准商品详情地址，请检查是否跳转到登录、地区选择或访问限制页。') from None
            if redirected_platform!=platform:
                raise CollectionError('商品页跳转到了其他平台。')
            stage='核对配送地区'
            delivery_context = _location(page,platform,snapshot['postal_code'])
            if human_challenge(page):
                started=time.monotonic()
                wait_for_human(page,destination,verification,enabled=manual)
                deadline+=time.monotonic()-started
                delivery_context = _location(page,platform,snapshot['postal_code'])
            stage='读取商品报价和画廊'
            if not wait_product_page(page, platform, identifier=snapshot['item_id'] if platform == 'amazon' else None):
                raise CollectionError('商品内容仍显示访问确认，请先完成人工验证。')
            value=read_product(page,platform)
            initial_identifier=value['item_id']
            from app.monitor_signals import read_signals
            signals = {}
            try:
                signals = read_signals(page, platform, snapshot['item_id']) if initial_identifier == snapshot['item_id'] and (snapshot.get('monitor_rating') or snapshot.get('monitor_variations')) else {}
                # Hydrated fields sometimes arrive after the title; retry only
                # missing signals once on the same page, without a new request.
                if initial_identifier == snapshot['item_id'] and (
                        snapshot.get('monitor_rating') and signals.get('rating', {}).get('count') is None or
                        snapshot.get('monitor_variations') and not signals.get('variation', {}).get('size_options', {}).get('complete')):
                    page.wait_for_timeout(1000)
                    refreshed = read_signals(page, platform, snapshot['item_id'])
                    for key in ('rating', 'variation'):
                        if key == 'rating' and signals.get(key, {}).get('count') is not None and refreshed.get(key, {}).get('count') is None:
                            continue
                        if key == 'variation' and signals.get(key, {}).get('verified') and not refreshed.get(key, {}).get('verified'):
                            continue
                        signals[key] = refreshed[key]
            except Exception:
                signals.setdefault('rating', {'value': None, 'count': None, 'count_reason': '商品评分区域解析未完成。'})
                signals.setdefault('variation', {'verified': False, 'reason': '商品变体关系解析未完成。'})
            count=value['gallery'].count()
            structured=value['structured']
            urls=list(structured['images'][:20]); failed=[]
            structured_complete=structured['gallery_complete']
            expected_count=len(structured['images']) if structured_complete else count or None
            # Complete product-scoped imageInfo avoids brittle carousel clicks.
            # JSON-LD can contain only the hero, so DOM thumbnails still fill gaps.
            limit=0 if structured_complete else min(count or 1,20)
            for index in range(limit):
                if time.monotonic()>deadline:
                    failed.append({'position':index+1,'reason':'本轮采集时间预算已用尽。'})
                    break
                try:
                    if count:
                        before=page.locator(value['hero_selector']).first.get_attribute('src')
                        if platform == 'amazon':
                            value['gallery'].nth(index).hover(timeout=3000)
                        else:
                            value['gallery'].nth(index).click(timeout=3000)
                        page.locator(value['hero_selector']).first.wait_for(timeout=5000)
                        if index:
                            page.wait_for_function('({selector,before})=>{const e=document.querySelector(selector);return e&&e.getAttribute("src")!==before}',arg={'selector':value['hero_selector'],'before':before},timeout=5000)
                    hero=page.locator(value['hero_selector']).first
                    page.wait_for_function('(selector)=>{const e=document.querySelector(selector);return e&&e.complete&&e.naturalWidth>0}',arg=value['hero_selector'],timeout=5000)
                    # Some platforms leave data-old-hires on the first image after
                    # carousel changes. Read the actual displayed source instead.
                    url=hero.evaluate('(e)=>e.currentSrc||e.src')
                    if not url or urlsplit(url).hostname not in IMAGE_HOSTS[platform]: raise ValueError()
                    if url not in urls: urls.append(url)
                except Exception: failed.append({'position':index+1,'reason':'画廊图片未能加载或来源未获验证。'})
            # Challenges may arrive asynchronously while reading the gallery.
            # Pause before accepting evidence, even when the product is underneath.
            if human_challenge(page):
                started=time.monotonic()
                wait_for_human(page,destination,verification,enabled=manual)
                deadline+=time.monotonic()-started
            value=read_product(page,platform)
            # Product identity and rating widgets may hydrate after the first
            # reading. Retry on the same product page before leaving for children.
            if value['item_id']==snapshot['item_id'] and (snapshot.get('monitor_rating') or snapshot.get('monitor_variations')) and (
                    not signals or snapshot.get('monitor_rating') and signals.get('rating',{}).get('count') is None):
                try:
                    refreshed=read_signals(page,platform,snapshot['item_id'])
                    for key in ('rating','variation'):
                        previous=signals.get(key,{})
                        if key=='rating' and previous.get('count') is not None and refreshed.get(key,{}).get('count') is None: continue
                        if key=='variation' and previous.get('verified') and not refreshed.get(key,{}).get('verified'): continue
                        signals[key]=refreshed[key]
                except Exception:
                    pass
            identity=value['item_id']==initial_identifier==snapshot['item_id'] and bool(value['title'])
            expected=snapshot.get('variant','').strip()
            if expected:
                selected=page.locator('#twister .selection, #twister .a-button-selected, #twister [aria-checked=true], [data-testid=variant-options] [aria-pressed=true], [data-testid=product-variants] [aria-checked=true]').all_text_contents()
                identity=identity and all(word.casefold() in (' '.join(selected)+' '+value['title']).casefold() for word in expected.split('|') if word.strip())
            postcode=platform=='walmart' or (delivery_context['status']=='verified' and bool(re.search(r'(?<!\d)'+re.escape(snapshot['postal_code'])+r'(?!\d)',value['postal_text'])) and value['shipping_verified'])
            if snapshot.get('seller_id') and value['seller_id']!=snapshot['seller_id']:
                price_error='指定卖家未出现在当前报价中；没有借用其他卖家的价格。'
            elif not value['seller_id']:
                price_error='当前报价卖家身份未能验证。'
            else: price_error=''
            page.screenshot(path=str(destination/'page.jpg'),type='jpeg',quality=75)
            stage='下载商品图片'
            images=[];reader=PublicReader()
            try:
                for index,url in enumerate(urls):
                    if time.monotonic()>deadline:
                        failed.append({'position':index+1,'reason':'本轮图片下载时间预算已用尽。'})
                        break
                    try:
                        # No redirected host or address is trusted; every download is DNS-pinned.
                        raw,_,_=reader.get(url,limit=20*1024*1024,redirects=0)
                        feature=features(raw)
                        if min(feature['width'],feature['height'])<160: raise ValueError('分辨率不足。')
                        name=f'image-{index+1:03}.bin'
                        (destination/name).write_bytes(raw)
                        images.append({'position':index+1,'source_url':url,'file':f'runs/{destination.name}/{name}','features':feature})
                    except Exception: failed.append({'position':index+1,'reason':'图片下载、解码或尺寸检查未完成。'})
            finally: reader.close()
            if human_challenge(page):
                started=time.monotonic()
                wait_for_human(page,destination,verification,enabled=manual)
                deadline+=time.monotonic()-started
            page.screenshot(path=str(destination/'page.jpg'),type='jpeg',quality=75)
            complete=bool(expected_count and expected_count<=20 and len(images)==expected_count and not failed and identity)
            # A mismatched specification must not erase a rating captured from
            # the correct product. Evaluation retains it as unverified only.
            if value['item_id']!=snapshot['item_id']:
                signals = {}
            variations = {}
            primary_screenshot = (destination/'page.jpg').read_bytes()
            from app.monitor_product_profile import complete_profile
            profile = complete_profile(page, platform, structured)
            if snapshot.get('monitor_variations') and platform == 'amazon':
                variations = collect_variations(page, snapshot, signals.get('variation', {}), identity=identity,
                    deadline=deadline, destination=destination, verification=verification, manual=manual)
            # A child-page verification must not replace the main product evidence.
            (destination/'page.jpg').write_bytes(primary_screenshot)
            return {**profile,'adapter':ADAPTER_VERSION,'browser_driver':'DrissionPage','network':network.public_info(),'observed_at':datetime.now(timezone.utc).isoformat(),
                'title':value['title'],'item_id':value['item_id'],'identity_verified':identity,
                'postal_code':snapshot['postal_code'],'context_verified':postcode,'seller':value['seller'],
                'postal_text':value['postal_text'],'delivery_context':delivery_context,
                'seller_id':value['seller_id'],'raw_price':value['raw_price'],'currency':value['currency'],
                'shipping_fee':value['shipping_fee'],
                'rating': signals.get('rating', {}), 'variations': variations,
                'variation_options':signals.get('variation', {}).get('size_options'),
                'price_error':price_error,'unavailable':value['unavailable'],'images':images,
                'gallery_expected':expected_count,'gallery_complete':complete,'failed_images':failed,
                'sources':{'price':value['price_source'],'images':structured.get('image_source','dom-carousel') if structured_complete else 'product-data-and-dom-carousel'},
                'screenshot':f'runs/{destination.name}/page.jpg',
                'warnings':([] if identity else ['商品或规格身份未验证。'])+([] if postcode else ['固定邮编和配送上下文未验证。'])+([] if expected_count else ['未能核对画廊总图数。'])+([] if value['shipping_fee']['cents'] is not None else ['运费未能确认，不能默认按免运费计算。'])}
        except CollectionError: raise
        except Exception as error:
            try: page.screenshot(path=str(destination/'page.jpg'),type='jpeg',quality=75)
            except Exception: pass
            if 'ERR_NETWORK_ACCESS_DENIED' in str(error):
                raise CollectionError('Chrome 的网络访问被本机运行权限或网络策略拒绝（ERR_NETWORK_ACCESS_DENIED）；尚未打开商品页。') from None
            raise CollectionError(stage+'失败：页面超时、结构变化或商品上下文未能完成读取。',True) from None
