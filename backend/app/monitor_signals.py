"""Product-scoped rating and conservative Amazon variation observations."""
import json
import re
from decimal import Decimal, InvalidOperation

ASIN = re.compile(r'^[A-Z0-9]{10}$')


def rating_value(raw):
    match = re.search(r'(?<![\d.])([0-5](?:\.\d+)?)\s*(?:out of 5|stars?|$)', str(raw or '').strip(), re.I)
    if not match:
        return None
    try:
        value = Decimal(match[1])
        return int(value * 100) if 0 <= value <= 5 and value * 100 == (value * 100).to_integral_value() else None
    except InvalidOperation:
        return None


def count_value(raw):
    text = str(raw or '').strip()
    if text.startswith('(') and text.endswith(')'):
        text = text[1:-1].strip()
    match = re.fullmatch(r'([\d,]+)\s*(?:(?:(?:global|customer)\s+)?ratings?|reviews?)?', text, re.I)
    if not match or not re.fullmatch(r'\d+|\d{1,3}(?:,\d{3})+', match[1]):
        return None
    return int(match[1].replace(',', ''))


def variation_data(scripts, identifier, parent_input=''):
    parents = {parent_input.upper()} if ASIN.fullmatch(parent_input.upper()) else set()
    children = set()
    for script in scripts:
        if len(script) > 3 * 1024 * 1024:
            continue
        # Only twister maps which explicitly contain the currently shown ASIN.
        maps = []
        for match in re.finditer(r'["\'](?:dimensionToAsinMap|asinVariationValues)["\']\s*:\s*(\{)', script):
            try:
                mapping, _ = json.JSONDecoder().raw_decode(script[match.start(1):])
            except ValueError:
                continue
            if not isinstance(mapping, dict):
                continue
            found = {str(v).upper() for v in mapping.values() if isinstance(v, str)} | {str(k).upper() for k in mapping}
            found = {v for v in found if ASIN.fullmatch(v)}
            if identifier in found:
                maps.append(found)
        if not maps:
            continue
        children.update(set.union(*maps))
        parents.update(value.upper() for value in re.findall(r'["\']parentAsin["\']\s*:\s*["\']([A-Z0-9]{10})["\']', script, re.I))
    parent = next(iter(parents)) if len(parents) == 1 else None
    return {'asin': identifier, 'parent': parent, 'children': sorted(children),
            'source': 'amazon-product-twister', 'verified': bool(parent),
            'reason': '' if parent else '未获取到唯一、明确的父体关系；不据此判定独立或拆分。'}


def read_size_options(page, identifier):
    """Read the product's rendered size controls, including unavailable options."""
    data = page.evaluate(r'''()=>{
        const visible=n=>!!n&&n.getClientRects().length>0&&getComputedStyle(n).visibility!=='hidden';
        const roots=Array.from(document.querySelectorAll('[id^="variation_size"], [id^="inline-twister-row-size"], [data-csa-c-dimension="size_name"]')).filter(visible);
        const options=[];let loading=false,collapsed=false;
        const asin=value=>{const match=String(value||'').toUpperCase().match(/(?:^|[^A-Z0-9])([A-Z0-9]{10})(?:$|[^A-Z0-9])/);return match?match[1]:null};
        for(const root of roots){
            loading=loading||root.getAttribute('aria-busy')==='true'||!!Array.from(root.querySelectorAll('[aria-busy="true"], .a-spinner-wrapper')).find(visible);
            collapsed=collapsed||Array.from(root.querySelectorAll('button,a,[role="button"]')).some(n=>visible(n)&&/^(see|show|view)\s+(all|more)/i.test(n.textContent.trim()));
            const nodes=Array.from(root.querySelectorAll('li, select option, button[data-asin], [role="radio"]'));
            for(const node of nodes){
                if(node.tagName!=='OPTION'&&!visible(node)){if(node.hasAttribute('data-asin')||node.hasAttribute('data-defaultasin'))collapsed=true;continue}
                if(node.tagName==='OPTION'&&(!node.value||node.disabled&&/select|choose/i.test(node.textContent)))continue;
                const nested=node.querySelector('[data-asin], [data-defaultasin], a[href*="/dp/"], [data-dp-url]');
                let id=null;
                for(const source of [node,nested]){if(!source)continue;for(const attr of ['data-asin','data-defaultasin','data-csa-c-item-id','data-dp-url','href','value']){id=asin(source.getAttribute(attr));if(id)break}if(id)break}
                const image=node.querySelector('img[alt]');
                let label=(node.getAttribute('title')||(image&&image.alt)||node.textContent||'').replace(/^click to select\s*/i,'').replace(/\s+/g,' ').trim().slice(0,160);
                if(!label)continue;
                const selected=node.tagName==='OPTION'?node.selected:node.getAttribute('aria-checked')==='true'||node.getAttribute('aria-pressed')==='true'||/\b(selected|swatchSelect|a-button-selected)\b/.test(node.className)||!!node.querySelector('.a-button-selected,[aria-checked="true"]');
                const unavailable=node.disabled||node.getAttribute('aria-disabled')==='true'||/unavailable|out.of.stock|swatchUnavailable/i.test(node.className+' '+(node.getAttribute('title')||''));
                options.push({asin:id,label,selected,available:!unavailable,dimension:root.id||'size_name'});
            }
        }
        const shown=document.querySelector('input#ASIN');
        return {roots:roots.length,options,complete:roots.length>0&&!loading&&!collapsed,loading,collapsed,shown:shown&&shown.value};
    }''')
    options, seen = [], set()
    for option in data['options']:
        if option.get('asin') is None and option.get('selected') and data.get('shown') == identifier:
            option['asin'] = identifier
        key = (option.get('asin'), option['label'])
        if key not in seen:
            seen.add(key)
            options.append(option)
    verified = data.get('shown') == identifier and bool(options)
    return {'source': 'amazon-visible-size-options', 'verified': verified,
        'complete': bool(data['complete'] and options), 'options': options,
        'asins': sorted({row['asin'] for row in options if row.get('asin')}),
        'reason': '' if verified and data['complete'] else '尺寸选项未完整加载、尚未展开，或商品身份未能核实。'}


def evaluate_size_options(snapshot, observation, previous=None):
    current = observation.get('variation_options') or {}
    expected = snapshot.get('expected_children', [])
    options = current.get('options', [])
    present = sorted(set(expected) & set(current.get('asins', [])))
    missing = sorted(set(expected) - set(present))
    unknown = any(not row.get('asin') for row in options)
    trustworthy = observation.get('identity_verified') and current.get('verified') and current.get('complete')
    result = {'method': 'visible-size-options-v1', 'status': 'unverified', 'coverage': 'partial',
        'expected': expected, 'present': present, 'missing': missing, 'options': options,
        'parents': {}, 'details': {asin: {'present': asin in present, 'verified': asin in present,
            'source': 'amazon-visible-size-options', 'reason': '' if asin in present else '未在当前尺寸选项中找到；需核实页面是否完整。'} for asin in expected},
        'reason': current.get('reason') or '尺寸选项证据不足，不能据此判断链接是否被拆。'}
    if not trustworthy or len(expected) < 2:
        return result
    if observation.get('delivery_context', {}).get('status') not in (None, 'verified'):
        result['reason'] = '配送邮编尚未核实，不能用其他地区的尺寸选项判定预期变体缺失。'
        return result
    if not missing:
        result.update(status='intact', coverage='complete', reason='所选子 ASIN 均仍出现在商品的尺寸变体选项中。')
    elif unknown:
        result['reason'] = '已读取尺寸名称，但部分选项未提供 ASIN，无法可靠判断预期链接是否缺失。'
    else:
        confirmed = bool(previous and previous.get('method') == result['method'] and
            previous.get('status') in ('suspected_split', 'split') and previous.get('missing') == missing and
            previous.get('present') == present)
        result.update(status='split' if confirmed else 'suspected_split', coverage='complete',
            reason=f'完整尺寸选项中缺少 {len(missing)} 个预期子 ASIN。'+('已独立复查确认变体缺失；此结论基于页面选项，不代表已证实后台父体拆分。' if confirmed else '将再检查一次；暂不将其判为已确认拆分。'))
        for asin in missing:
            result['details'][asin]['reason'] = '未出现在已完整读取的尺寸选项中。'
    return result


def read_signals(page, platform, identifier):
    rating = {'value': None, 'count': None, 'source': 'product-page', 'count_kind': 'rating'}
    # JSON-LD is accepted only for the identified product, never a recommendation.
    from app.monitor_collector import product_url
    for raw in page.locator('script[type="application/ld+json"]').all_text_contents():
        if len(raw) > 3 * 1024 * 1024:
            continue
        try:
            parsed = json.loads(raw)
        except ValueError:
            continue
        for document in parsed if isinstance(parsed, list) else [parsed]:
            if not isinstance(document, dict):
                continue
            graph=document.get('@graph', [document])
            if not isinstance(graph,list): continue
            for product in graph:
                if not isinstance(product, dict) or product.get('@type') != 'Product':
                    continue
                ids = {str(product.get(k, '')) for k in ('sku', 'productID', 'asin')}
                try:
                    site, item, _ = product_url(str(product.get('url', '')))
                    if site == platform:
                        ids.add(item)
                except ValueError:
                    pass
                aggregate = product.get('aggregateRating')
                if identifier in ids and isinstance(aggregate, dict):
                    rating.update(value=rating_value(aggregate.get('ratingValue')),
                                  count=count_value(aggregate.get('ratingCount', aggregate.get('reviewCount'))), source='product-json-ld',
                                  count_kind='rating' if aggregate.get('ratingCount') is not None else 'review')
    if platform == 'walmart':
        for raw in page.locator('script#__NEXT_DATA__').all_text_contents():
            if len(raw) > 12 * 1024 * 1024:
                continue
            try:
                product = json.loads(raw)['props']['pageProps']['initialData']['data']['product']
                if not isinstance(product, dict) or str(product.get('usItemId', '')) != identifier:
                    continue
                details = product.get('rating')
                details = details if isinstance(details, dict) else product
                value = rating_value(details.get('averageRating', details.get('averageOverallRating', product.get('rating'))))
                count = count_value(details.get('numberOfReviews', details.get('totalReviewCount')))
                if value is not None and rating['value'] is None:
                    rating.update(value=value, source='walmart-initial-data')
                if count is not None and rating['count'] is None:
                    rating.update(count=count, count_kind='review', count_source='walmart-initial-data')
            except (ValueError, KeyError, TypeError):
                continue
    selectors = (['#averageCustomerReviews #acrPopover', '#acrPopover'], [
        '#acrCustomerReviewText', '#averageCustomerReviews #acrCustomerReviewLink',
        '#reviewsMedley [data-hook="total-review-count"]']) if platform == 'amazon' else (
        ['main [itemprop="aggregateRating"] [itemprop="ratingValue"]'], ['main [itemprop="aggregateRating"] [itemprop="reviewCount"]'])
    for key, choices, parser in [('value', selectors[0], rating_value), ('count', selectors[1], count_value)]:
        for selector in choices:
            node = page.locator(selector).first
            if not node.count():
                continue
            candidates = [node.get_attribute(attr) for attr in ('content', 'aria-label', 'title')]
            candidates.append(node.text_content(timeout=2000))
            value = None
            for raw in candidates:
                if not raw:
                    continue
                if key == 'count' and re.search(r'\d[\d.,]*\s*[kmb]\b', raw, re.I):
                    rating['count_text'] = raw.strip()[:160]
                value = parser(raw)
                if value is not None:
                    break
            if value is not None:
                rating[key] = value
                if key == 'count':
                    rating.update(count_text=str(raw).strip()[:160], count_source=selector,
                                  count_kind='rating' if re.search(r'\bratings?\b', str(raw), re.I) else
                                  'review' if re.search(r'\breviews?\b', str(raw), re.I) or platform == 'walmart' else 'rating')
                break
    rating['count_reason'] = '' if rating['count'] is not None else (
        '页面只提供缩写数量，保留原文，不推算精确数量。' if rating.get('count_text') else '商品评分区域未返回可核实的数量；未按零处理。')
    variation = {'asin': identifier, 'parent': None, 'children': [], 'verified': False, 'reason': '仅支持 Amazon 变体关系监控。'}
    if platform == 'amazon':
        try:
            node = page.locator('input#parentASIN, input[name="parentASIN"]').first
            parent = node.get_attribute('value') if node.count() else ''
            scripts = page.locator('script').all_text_contents()
            variation = variation_data(scripts, identifier, parent or '')
        except Exception:
            variation.update(reason='商品变体区域读取未完成；评分证据仍保留。')
        try:
            variation['size_options'] = read_size_options(page, identifier)
        except Exception:
            variation['size_options'] = {'verified': False, 'complete': False, 'options': [], 'asins': [], 'reason': '尺寸选项读取未完成。'}
    rating['scope'] = variation.get('parent') or identifier
    return {'rating': rating, 'variation': variation}


def evaluate_rating(snapshot, observation, previous=None):
    if not snapshot.get('monitor_rating', False):
        return {'status': 'disabled'}
    current = observation.get('rating', {})
    if not observation.get('identity_verified') or current.get('value') is None:
        captured={key:current[key] for key in ('value','count','count_text','count_kind','count_reason','count_source','scope') if key in current}
        return {**captured,'status': 'unverified', 'reason': '页面读取值仅供参考：商品或规格尚未验证，暂不建立评分基准或触发评分告警。' if current.get('value') is not None else '未能读取已确认商品的评分，不当作评分归零。'}
    result = {'status': 'baseline', **current}
    if previous and previous.get('scope') == current.get('scope') and previous.get('value') is not None:
        delta = current['value'] - previous['value']
        count_changed = (current.get('count') is not None and previous.get('count') is not None
                         and current.get('count_kind', 'rating') == previous.get('count_kind', 'rating')
                         and current['count'] != previous['count'])
        result.update(status='changed' if delta or count_changed else 'unchanged',
                      previous_value=previous['value'], previous_count=previous.get('count'), delta=delta,
                      alert=abs(delta) >= snapshot.get('rating_threshold', 10) and delta != 0)
    return result


def evaluate_variations(snapshot, observation, previous=None):
    if not snapshot.get('monitor_variations', False):
        return {'status': 'disabled'}
    if isinstance(observation.get('variation_options'), dict):
        return evaluate_size_options(snapshot, observation, previous)
    expected = snapshot.get('expected_children', [])
    rows = observation.get('variations', {})
    parents = {asin: rows[asin]['parent'] for asin in expected if rows.get(asin, {}).get('verified')
               and ASIN.fullmatch(str(rows[asin].get('parent') or ''))}
    checked = len(parents) == len(expected) and len(expected) >= 2
    groups = sorted(set(parents.values()))
    result = {'status': 'unverified', 'parents': parents, 'expected': expected, 'coverage': 'complete' if checked else 'partial',
              'details': {asin: rows.get(asin, {'verified': False, 'reason': '本轮没有取得该子 ASIN 的页面证据。'}) for asin in expected},
              'reason': '父体证据不足；缺失、下架或采集失败不直接判定为拆分。'}
    if checked and len(groups) == 1:
        result.update(status='parent_changed' if snapshot.get('expected_parent') and groups[0] != snapshot['expected_parent'] else 'intact',
                      reason='所选子 ASIN 仍在同一变体组。', parent=groups[0])
    elif len(groups) > 1:
        # Two independent readings, at least one minute apart, confirm the same grouping.
        confirmed = previous and previous.get('parents') == parents and previous.get('status') in ('suspected_split', 'split')
        result.update(status='split' if confirmed else 'suspected_split', reason='子 ASIN 出现不同父体归属。' + ('已复查确认。' if confirmed else '将安排一次复查后再确认。'))
    return result
