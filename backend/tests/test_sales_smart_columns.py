import json

import pytest
from sqlalchemy.orm import Session

from app.sales_analysis import SalesReport, ad_daily_date, mapping, report_kind
from test_auth import accounts
from test_material_registry import workbook
from test_sales_analysis import BASE, analyze, link


HEADERS = ['预算货币','日期范围','广告主账户 ID','推广的商品编号','推广的商品父级编号',
           '推广的商品 SKU-Advertised product SKU','推广的商品站点-Advertised product marketplace',
           '广告活动名称','广告组名称','展示量','点击量','总成本','购买量','销售额','已售商品数量',
           '推广商品的销量','销售额（光环）']
ROW = ['USD','2026年12月19日 - 2026年12月19日','provider-account-id','B000000001','B000000009',
       'Online-M','AMAZON.COM','campaign','group',100,10,'12.50',2,'50.00',3,'999','999']


def upload(client, rows=None):
    response=client.post(BASE+'/imports/preview',files={'file':('Advertised_product.xlsx',workbook(HEADERS,rows or [ROW]))})
    assert response.status_code==200,response.text
    preview=response.json();sheet=preview['sheets'][0]
    settings={'sheet':sheet['sheet'],'kind':sheet['kind'],**sheet['suggested'],
              'mapping':sheet['mapping'],'selected_sales':['甲']}
    return preview,settings


def test_semantic_columns_keep_total_sales_and_child_asin_separate():
    columns=mapping('ads',HEADERS)
    assert report_kind(HEADERS)=='ads'
    assert columns['asin']==3 and columns['seller_sku']==5
    assert columns['spend']==11 and columns['ad_sales']==13 and columns['ad_units']==14
    english=['Date range','Advertised product ID','Advertised product SKU','Total cost','Sales','Purchases','Units sold']
    mapped=mapping('ads',english)
    assert report_kind(english)=='ads'
    assert mapped['asin']==1 and mapped['spend']==3 and mapped['ad_sales']==4
    assert mapping('ads',['销售额（光环）','推广商品的销量'])['ad_sales']==-1
    assert mapping('ads',['Date','Advertised ASIN','Spend','Spend'])['spend']==-1
    assert mapping('ads',['广告SKU / other'])['seller_sku']==-1
    assert mapping('ads',['日期-Date','广告ASIN-Advertised ASIN','总成本-Total cost'])['spend']==2


@pytest.mark.parametrize('raw', ['2026-12-19','2026年12月19日','2026年12月19日 - 2026年12月19日',
                                '2026/12/19 至 2026/12/19','2026-12-19 to 2026-12-19'])
def test_daily_dates_and_same_day_ranges(raw):
    assert ad_daily_date(raw)=='2026-12-19'


@pytest.mark.parametrize('raw', ['2026年11月24日 - 2026年11月29日','2026-11-24~2026-11-29'])
def test_period_totals_never_invent_daily_values(raw):
    with pytest.raises(ValueError,match='多日汇总'):
        ad_daily_date(raw)


def test_new_format_sales_match_daily_commit_and_original_preserved(accounts):
    client,_,_,_=accounts;link(client)
    preview,settings=upload(client)
    sheet=preview['sheets'][0]
    assert settings['kind']=='ads' and settings['account']=='AM01'
    assert settings['marketplace']=='US' and settings['currency']=='USD'
    assert settings['start']==settings['end']=='2026-12-19'
    assert not sheet['date_errors']
    options=client.post(BASE+'/imports/'+preview['id']+'/sales-options',json=settings)
    assert options.status_code==200,options.text
    assert options.json()['options']==[{'name':'甲','rows':1}]
    response=client.post(BASE+'/imports/'+preview['id']+'/confirm',json=settings)
    assert response.status_code==200,response.text
    result=analyze(client,kind='ads',grain='day')
    assert result['rows']==1 and result['totals']['spend']==12.5
    assert result['totals']['ad_sales']==50 and result['totals']['ad_units']==3
    assert result['trend'][0]['period']=='2026-12-19'
    assert any('源报表归因口径' in warning for warning in result['warnings'])
    facts=client.get(BASE+'/facts').json()['items']
    assert facts[0]['attribution']['dimensions']['sales']=='甲'
    assert client.get(BASE+'/imports/'+preview['id']+'/file').content[:2]==b'PK'


def test_multi_day_export_still_resolves_sales_but_cannot_be_committed_as_daily(accounts):
    client,_,_,_=accounts;link(client)
    row=[*ROW];row[1]='2026年11月24日 - 2026年11月29日'
    preview,settings=upload(client,[row])
    assert '多日汇总' in preview['sheets'][0]['date_basis']
    options=client.post(BASE+'/imports/'+preview['id']+'/sales-options',json=settings)
    assert options.json()['options']==[{'name':'甲','rows':1}]
    checked=client.post(BASE+'/imports/'+preview['id']+'/check',json=settings)
    assert checked.status_code==200,checked.text
    assert checked.json()['invalid']==1 and checked.json()['rows']==0
    assert '每日' in checked.json()['errors'][0]['message']
    assert client.post(BASE+'/imports/'+preview['id']+'/confirm',json=settings).status_code==422
    assert analyze(client,kind='ads')['rows']==0


def test_existing_preview_reuses_new_mapping_without_rewriting_saved_payload(accounts):
    client,_,engine,_=accounts;link(client)
    preview,_=upload(client)
    old_metadata={'sheets':[{'kind':'','mapping':{}}]}
    with Session(engine) as session:
        report=session.get(SalesReport,preview['id'])
        payload=report.payload;file_hash=report.file_hash
        report.metadata_json=json.dumps(old_metadata);session.commit()
    imports=client.get(BASE+'/imports').json()
    resumed=next(r for r in imports if r['id']==preview['id'])
    assert resumed['metadata']['sheets'][0]['kind']=='ads'
    assert resumed['metadata']['sheets'][0]['mapping']['asin']==3
    with Session(engine) as session:
        report=session.get(SalesReport,preview['id'])
        assert json.loads(report.metadata_json)==old_metadata
        assert report.payload==payload and report.file_hash==file_hash and report.status=='preview'


def test_new_format_only_imports_selected_sales(accounts):
    client,_,_,_=accounts;link(client)
    link(client,asin='B000000002',seller_sku='Other',sales='乙')
    other=[*ROW];other[3]='B000000002';other[5]='Other'
    other[1]='2026年11月24日 - 2026年11月29日'
    preview,settings=upload(client,[ROW,other])
    options=client.post(BASE+'/imports/'+preview['id']+'/sales-options',json=settings).json()
    assert {o['name'] for o in options['options']}=={'甲','乙'}
    response=client.post(BASE+'/imports/'+preview['id']+'/confirm',json=settings)
    assert response.status_code==200,response.text
    assert response.json()['report']['selection']['excluded_rows']==1
    result=analyze(client,kind='ads')
    assert result['rows']==1 and result['totals']['spend']==12.5
