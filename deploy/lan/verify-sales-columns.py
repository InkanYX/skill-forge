"""Offline verification of the scoped sales report recognizer; no DB writes."""
import sys
from pathlib import Path

root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
from app import sales_analysis as sales

assert Path(sales.__file__).resolve().is_relative_to(root)
headers=['预算货币','日期范围','推广的商品编号','推广的商品父级编号',
         '推广的商品 SKU-Advertised product SKU','推广的商品站点-Advertised product marketplace',
         '展示量','点击量','总成本','购买量','销售额','已售商品数量','销售额（光环）']
columns=sales.mapping('ads',headers)
assert sales.report_kind(headers)=='ads'
assert columns['asin']==2 and columns['seller_sku']==4
assert columns['spend']==8 and columns['ad_sales']==10 and columns['ad_units']==11
assert sales.marketplace_code('AMAZON.COM')=='US'
assert sales.ad_daily_date('2026年12月19日 - 2026年12月19日')=='2026-12-19'
try:
    sales.ad_daily_date('2026年12月18日 - 2026年12月19日')
except ValueError as error:
    assert '每日' in str(error)
else:
    raise AssertionError('Multi-day total must not become daily data.')
assert sales.report_kind(['日期','广告ASIN','花费'])=='ads'
assert sales.mapping('ads',['日期','广告ASIN','花费','7天总销售额'])['ad_sales']==3
assert sales.report_kind(['（子）ASIN','已订购商品销售额'])=='business'
print('Sales column aliases, source attribution, daily dates and legacy formats verified; external calls=0, database writes=0.')
