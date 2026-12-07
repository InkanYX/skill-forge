from test_auth import accounts
from test_material_registry import workbook
from test_sales_analysis import BASE, HEADERS, ROW, ADROW, preview, commit, analyze, link


def test_long_filename_period_preserved_and_custom_confirmed(accounts):
    client,_,_,_=accounts;link(client)
    response=client.post(BASE+'/imports/preview',files={'file':('销售2026-11-01至2026-11-30.xlsx',workbook(HEADERS,[ROW]))})
    assert response.status_code==200
    batch=response.json();sheet=batch['sheets'][0];suggested=sheet['suggested']
    assert suggested['start']=='2026-11-01' and suggested['end']=='2026-11-30'
    assert suggested['period_mode']=='custom'
    settings={'sheet':sheet['sheet'],'kind':'business',**suggested,'mapping':sheet['mapping'],'selected_sales':['甲']}
    check=client.post(BASE+'/imports/'+batch['id']+'/check',json=settings)
    assert check.status_code==200,check.text
    result=client.post(BASE+'/imports/'+batch['id']+'/confirm',json=settings)
    assert result.status_code==200,result.text
    assert result.json()['metadata']['period_mode']=='custom'
    fact=client.get(BASE+'/facts').json()['items'][0]
    assert fact['start']=='2026-11-01' and fact['end']=='2026-11-30'
    assert fact['metrics']['sales']=='100.10'


def test_custom_period_ads_use_inclusive_boundaries_and_partial_filter_does_not_split(accounts):
    client,_,_,_=accounts;link(client)
    sales=commit(client,[[*ROW[:6],'1000',ROW[7]]],period_mode='custom',start='2026-11-01',end='2026-11-30')
    ads=[[day,*ADROW[1:8],spend,*ADROW[9:]] for day,spend in [('2026-10-31','900'),('2026-11-01','10'),('2026-11-30','20'),('2026-12-01','800')]]
    commit(client,ads,ads=True)
    result=analyze(client)
    assert result['totals']['sales']==1000 and result['totals']['spend']==30
    assert result['totals']['promotion_ratio']==0.03
    assert len(result['trend'])==1 and result['trend'][0]['ad_days']==2
    assert result['period']=={'start':'2026-11-01','end':'2026-11-30'}
    assert analyze(client,start='2026-11-02',end='2026-11-29')['excluded']['partial_period']==1
    assert analyze(client,batch_id=sales['id'])['totals']['sales']==1000


def test_custom_period_validation_and_daily_ads_dates_unchanged(accounts):
    client,_,_,_=accounts;link(client)
    p,s=preview(client)
    for patch in ({'period_mode':'custom','start':'2026-11-30','end':'2026-11-01'},
                  {'period_mode':'custom','start':'','end':'2026-11-01'},
                  {'period_mode':'custom','start':'2026-02-30','end':'2026-11-01'},
                  {'period_mode':'invalid'}, {'end':'2026-11-30'}):
        response=client.post(BASE+'/imports/'+p['id']+'/confirm',json=s|patch)
        assert response.status_code==422,response.text
    assert client.get(BASE+'/facts').json()['total']==0
    day=commit(client,period_mode='custom',start='2026-11-03',end='2026-11-03')
    assert day['start']==day['end']=='2026-11-03'
    ad=commit(client,ads=True,period_mode='custom',start='2020-01-01',end='2020-01-01')
    assert ad['start']==ad['end']==ADROW[0]


def test_overlapping_custom_reports_do_not_double_count_and_old_versions_remain(accounts):
    client,_,_,_=accounts;link(client)
    old=commit(client,period_mode='custom',end='2026-11-30')
    latest=commit(client,[[*ROW[:6],'200',ROW[7]]],period_mode='custom',end='2026-11-30')
    assert analyze(client)['totals']['sales']==200
    assert analyze(client,batch_id=old['id'])['totals']['sales']==100.1
    commit(client,start='2026-11-08',end='2026-11-14')
    assert analyze(client)['excluded']['overlapping_period']==2
    assert analyze(client,batch_id=latest['id'])['totals']['sales']==200
