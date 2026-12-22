"""Streaming CSV/XLSX parser; no model calls, no full-file lists."""
import csv
import codecs
import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

ALIASES = {
    'period': ['日期范围', '日期', 'Date range', 'Date'],
    'start': ['开始日期', 'Start Date'], 'end': ['结束日期', 'End Date'],
    'account': ['广告主账户 ID', '广告主账号ID', 'Advertiser account ID', '账户ID'],
    'account_name': ['广告主账户名称', '广告主账号名称', 'Advertiser account name'],
    'currency': ['预算货币', '货币', 'Currency'],
    'marketplace': ['推广的商品站点-Advertised product marketplace', '站点', 'Advertised product marketplace'],
    'portfolio': ['广告组合名称', 'Portfolio name'],
    'campaign_id': ['广告活动编号', 'Campaign ID'], 'campaign': ['广告活动名称', 'Campaign name'],
    'ad_group_id': ['广告组编号', 'Ad group ID'], 'ad_group': ['广告组名称', 'Ad group name'],
    'term': ['搜索词', 'Customer search term', 'Search term'],
    'asin': ['推广的商品编号', '推广ASIN', 'ASIN', 'Advertised ASIN'],
    'seller_sku': ['推广的商品 SKU-Advertised product SKU', 'Seller SKU', 'SKU', 'online_sku'],
    'impressions': ['展示量', 'Impressions'], 'clicks': ['点击量', 'Clicks'],
    'spend': ['总成本', '花费', 'Spend', 'Total cost'],
    'purchases': ['购买量', 'Purchases', 'Orders'], 'sales': ['销售额', 'Sales'],
    'units': ['已售商品数量', 'Units sold'],
    'spu': ['SPU料号', 'SPU', '料号'], 'product_name': ['产品名称', '推广的商品名称', 'Product name'],
    'category': ['品类', '产品类型', '推广的商品品类', 'Category'],
}
REQUIRED_ADS = {'currency', 'term', 'spend', 'sales', 'impressions', 'clicks', 'purchases'}
NUMBERS = ('impressions', 'clicks', 'spend', 'purchases', 'sales', 'units')


def store_from_filename(filename):
    """A report belongs to the shop named before its first filename separator."""
    return re.split(r'[-_－—]', Path(filename).stem, maxsplit=1)[0].strip()[:120]


def clean(value):
    if value is None: return ''
    if isinstance(value, (date, datetime)): return value.strftime('%Y-%m-%d')
    text = str(value).strip()
    if text.startswith('="') and text.endswith('"'): text = text[2:-1]
    if len(text) > 16000: raise ValueError('单个单元格超过 16,000 字符。')
    return text


def normal(value):
    return re.sub(r'[\s_\-（）()]', '', str(value)).casefold()


SITE_CODES={'COM':'US','CO.UK':'UK','GB':'UK','CO.JP':'JP','COM.AU':'AU','COM.MX':'MX','COM.BR':'BR','COM.TR':'TR','COM.BE':'BE','COM.SG':'SG'}

def site(value):
    text = clean(value).upper()
    if text in ('英国', 'GB', 'AMAZON_GB'): return 'UK'
    if text in ('美国', '德国', '法国'): return {'美国':'US', '德国':'DE', '法国':'FR'}[text]
    text=re.sub(r'^U?AMAZON[_ .-]?', '', text)
    return SITE_CODES.get(text,text)


def day(value):
    text = clean(value)
    found = re.fullmatch(r'(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?', text)
    if not found: raise ValueError('日期需包含年、月、日；不推测日期格式或分摊跨月数据。')
    return date(*map(int, found.groups())).isoformat()


def period(row):
    if row.get('start'):
        start = day(row['start']); end = day(row.get('end') or row['start'])
    else:
        text = row.get('period', '')
        parts = re.findall(r'\d{4}[年/.-]\d{1,2}[月/.-]\d{1,2}日?', text)
        if not parts or len(parts) > 2: raise ValueError('无法识别完整日期范围。')
        start, end = day(parts[0]), day(parts[-1])
    if start > end: raise ValueError('开始日期晚于结束日期。')
    return start, end


def number(value, integer=False):
    text = clean(value)
    if not text: return None
    try: result = Decimal(text.replace(',', ''))
    except InvalidOperation: raise ValueError('数值格式错误。') from None
    if not result.is_finite() or result < 0 or result >= Decimal('1e18'):
        raise ValueError('指标必须是有限的非负数且小于 10¹⁸。')
    if integer and result != result.to_integral_value(): raise ValueError('展示量和点击量必须为整数。')
    return int(result) if integer else result


def raw_rows(path, sheet='', encoding='auto',stop=None):
    if Path(path).suffix.lower() == '.csv':
        csv.field_size_limit(16000)
        if encoding == 'auto':
            with open(path, 'rb') as probe: sample = probe.read(128 * 1024)
            try: codecs.getincrementaldecoder('utf-8-sig')().decode(sample,final=False); encoding = 'utf-8-sig'
            except UnicodeDecodeError: encoding = 'gb18030'
            if sample.startswith((b'\xff\xfe',b'\xfe\xff')):encoding='utf-16'
        if encoding not in ('utf-8-sig', 'gb18030', 'utf-16'): raise ValueError('不支持此编码。')
        with open(path, encoding=encoding, newline='') as stream:
            sample = stream.read(8192); stream.seek(0)
            try: dialect = csv.Sniffer().sniff(sample, delimiters=',;\t')
            except csv.Error: dialect = csv.excel
            yield from csv.reader(stream, dialect)
    else:
        from app.historical_ads_xlsx import stream_xlsx
        with zipfile.ZipFile(path) as package:
            if len(package.infolist()) > 10000 or sum(i.file_size for i in package.infolist()) > 16 * 1024**3:
                raise ValueError('Excel 解压后过大或包含过多文件，请拆分或改用 CSV。')
            if any(i.filename.endswith('vbaProject.bin') for i in package.infolist()):
                raise ValueError('不支持包含宏的工作簿。')
            yield from stream_xlsx(package,path,sheet,stop)


def detect(headers, overrides=None):
    if len(headers) > 100: raise ValueError('最多支持 100 列，请使用广告原始报表。')
    normalized = [normal(h) for h in headers]
    result = {}
    for key, names in ALIASES.items():
        matches = [i for i, value in enumerate(normalized) if value in {normal(n) for n in names}]
        if len(matches) == 1: result[key] = matches[0]
    for key, column in (overrides or {}).items():
        if key not in ALIASES or not isinstance(column, int) or not 0 <= column < len(headers):
            raise ValueError('字段映射不正确。')
        result[key] = column
    return result


def preview(path, settings, kind):
    iterator = raw_rows(path, settings.get('sheet', ''), settings.get('encoding', 'auto'))
    try:
        headers = [clean(v) for v in next(iterator)]
        mapping = detect(headers, settings.get('mapping'))
        missing = sorted((REQUIRED_ADS if kind == 'ads' else {'account', 'marketplace', 'spu'}) - mapping.keys())
        if kind == 'ads' and not ({'period', 'start'} & mapping.keys()): missing.append('period')
        if kind == 'relations' and not ({'asin', 'seller_sku'} & mapping.keys()): missing.append('asin')
        samples = []
        for _, row in zip(range(5), iterator): samples.append([clean(v) for v in row[:100]])
        return {'headers':headers, 'mapping':mapping, 'missing':missing, 'samples':samples}
    except StopIteration: raise ValueError('表格为空。') from None
    finally: iterator.close()


def records(path, settings, kind, on_headers=None,stop=None):
    iterator = raw_rows(path, settings.get('sheet', ''), settings.get('encoding', 'auto'),stop)
    try:
        headers = [clean(v) for v in next(iterator)]
        mapping = detect(headers, settings.get('mapping'))
        required=REQUIRED_ADS if kind=='ads' else {'account','marketplace','spu'}
        missing=required-mapping.keys()
        if kind=='ads' and not ({'period','start'} & mapping.keys()):missing=missing|{'period'}
        if kind=='relations' and not ({'asin','seller_sku'} & mapping.keys()):missing=missing|{'asin'}
        if missing:raise ValueError('缺少字段：'+', '.join(sorted(missing)))
        if on_headers:on_headers(headers)
        for index, cells in enumerate(iterator, 2):
            if not any(v is not None and str(v).strip() for v in cells): continue
            try:
                if len(cells)>len(headers): raise ValueError('列数与表头不一致。')
                if len(cells)<len(headers):
                    if Path(path).suffix.lower()=='.csv':raise ValueError('列数与表头不一致。')
                    cells=[*cells,*['']*(len(headers)-len(cells))]
                original = {str(i):clean(v) for i,v in enumerate(cells)}
                if sum(len(v) for v in original.values())>128000:raise ValueError('单行内容过长，请使用原始广告报表。')
                row = {key:clean(cells[i]) for key,i in mapping.items()}
                if kind == 'ads':
                    store = clean(settings.get('store') or store_from_filename(Path(path).name))
                    row['account'] = row.get('account') or store
                    row['marketplace'] = row.get('marketplace') or settings.get('default_marketplace') or 'UNSPECIFIED'
                for key in ('account', 'marketplace'):
                    if not row.get(key): raise ValueError('缺少账户或站点。')
                for key in ('account', 'campaign_id', 'ad_group_id'):
                    if re.fullmatch(r'[\d.]+E[+-]?\d+', row.get(key,''), re.I):
                        raise ValueError('编号已变成科学计数法，请从原始报表重新导出为文本。')
                row['marketplace'] = site(row['marketplace'])
                if kind == 'relations':
                    if not row.get('spu') or not (row.get('asin') or row.get('seller_sku')):
                        raise ValueError('对应关系需填写料号以及 ASIN 或 SKU。')
                    start = day(row['start']) if row.get('start') else '0001-01-01'
                    end = day(row['end']) if row.get('end') else '9999-12-31'
                    if start > end: raise ValueError('关系生效日期倒置。')
                    keys = ('account','marketplace','asin','seller_sku','spu','product_name','category')
                    value = {k:row.get(k,'') for k in keys}
                    value.update(start=start, end=end, details=original)
                else:
                    start,end = period(row)
                    currency = row.get('currency','').upper()
                    if not re.fullmatch('[A-Z]{3}', currency): raise ValueError('请提供三位货币代码。')
                    term = row.get('term','')
                    keys = ('account','account_name','campaign_id','campaign','ad_group_id','ad_group','portfolio','asin','seller_sku','marketplace')
                    value = {k:row.get(k,'') for k in keys}
                    value.update(start=start, end=end, currency=currency, term=term,
                                 term_key=re.sub(r'\s+', ' ', term).casefold(),
                                 term_kind='asin' if re.fullmatch(r'B0[A-Z0-9]{8}',term,re.I) else 'text' if term else 'missing')
                    for key in NUMBERS:
                        result = number(row.get(key,''), key in ('impressions','clicks'))
                        if result is None and key != 'units': raise ValueError('基础指标缺失：'+key)
                        value[key] = result
                    value['details'] = original
                limits = {'account':120,'account_name':255,'campaign_id':100,'ad_group_id':100,'marketplace':24,
                          'asin':20,'seller_sku':255,'spu':100,'category':255}
                if any(len(str(v)) > limits.get(k,1000) for k,v in value.items() if isinstance(v,str)):
                    raise ValueError('字段长度超出范围。')
                yield index, value, ''
            except ValueError as exc: yield index, None, str(exc)
    finally: iterator.close()
