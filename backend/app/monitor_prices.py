"""Exact shipping fee readings; unknown and explicitly free are distinct."""
import re
from decimal import Decimal, InvalidOperation

PRICE_BASIS='item-plus-shipping-v1'
AMOUNT=r'((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)(?![\d.,])'


def shipping_fee(text):
    """Only accept unconditional shipping amounts, not pickup or order thresholds."""
    text=' '.join((text or '').split())
    result={'status':'unknown','cents':None,'raw_text':text[:1500]}
    if not text or re.search(r'orders?\s*(?:over|of|above|\$)|with (?:prime|membership|walmart\+)|prime members|free (?:trial|30.day)|free (?:shipping|delivery) on \$|calculated at checkout|from\s*\$|starting at|\$\s*\d+(?:\.\d+)?\s*[-–]',text,re.I):
        return result
    values=[]
    for pattern in (r'(?:shipping|delivery)\s*(?:fee|cost|charge)?\s*:?\s*(?:US\s*)?\$\s*'+AMOUNT,
                    r'\$\s*'+AMOUNT+r'\s*(?:for\s+)?(?:shipping|delivery)\b'):
        for match in re.finditer(pattern,text,re.I):
            try:
                value=Decimal(match[1].replace(',',''))*100
                if value.is_finite() and 0<=value<=10000000000 and value==value.to_integral_value(): values.append(int(value))
            except InvalidOperation: pass
    free=bool(re.search(r'\bfree\s+(?:shipping|delivery)\b|\b(?:shipping|delivery)\s*(?:fee|cost)?\s*:?\s*free\b',text,re.I))
    if free: values.append(0)
    if values and len(set(values))==1:
        return {**result,'status':'free' if values[0]==0 else 'paid','cents':values[0]}
    return result


def read_shipping(page,platform):
    if platform=='amazon':
        selectors=['#mir-layout-DELIVERY_BLOCK-slot-PRIMARY_DELIVERY_MESSAGE_LARGE','#deliveryBlockMessage','#mir-layout-DELIVERY_BLOCK']
    else:
        selectors=['[data-testid="shipping-fee"]','[data-testid="fulfillment-shipping-details"]',
                   '[data-testid="shipping-details"]','[data-testid="fulfillment-shipping"]']
    texts=[]
    for selector in selectors:
        nodes=page.locator(selector)
        for node in nodes.all():
            if node.is_visible(): texts.append(node.inner_text(timeout=2500))
    if platform=='walmart':
        # A bounded ancestor of the current purchase fulfillment heading, not
        # a search across recommendations or other seller offers.
        headings=page.get_by_text(re.compile(r"^How you.ll get this item:?$",re.I))
        if headings.count()==1:
            node=headings.first
            for _ in range(3):
                node=node.locator('..')
                text=node.inner_text(timeout=2500)
                if len(text)>2200: break
                texts.append(text)
    readings=[shipping_fee(text) for text in texts]
    known=[value for value in readings if value['cents'] is not None]
    if known and len({value['cents'] for value in known})==1:
        return {**known[0],'source':'current-offer-delivery'}
    return {'status':'unknown','cents':None,'raw_text':' | '.join(texts)[:1500],'source':'current-offer-delivery'}
