import pytest
from app.sales_analysis import filename_period, totals
from test_auth import accounts, member
from test_sales_analysis import BASE, ROW, ADROW, analyze, commit, link, preview


@pytest.mark.parametrize('name,start,end',[
    ('销售周报_2026-11-23_2026-11-29.xlsx','2026-11-23','2026-11-29'),
    ('销售额2026.11.23至11.29.xlsx','2026-11-23','2026-11-29'),
    ('销售额20261123-20261129.xlsx','2026-11-23','2026-11-29'),
    ('周报2026年12月28日-2027年1月3日.xlsx','2026-12-28','2027-01-03'),
    ('周报2026-12-28~1.3.xlsx','2026-12-28','2027-01-03'),
    ('销售2026-11-01至2026-11-30.xlsx','2026-11-01','2026-11-30'),
])
def test_filename_week(name,start,end):
    assert filename_period(name)['start']==start
    assert filename_period(name)['end']==end


def test_no_invented_filename_period():
    for name in ('BusinessReport-01-12-26.xlsx','销售2026-11-01.xlsx','2026-11-30至2026-11-01.xlsx','2026-02-30至2026-03-02.xlsx'):
        assert filename_period(name) is None
    assert totals([{'sales':'0','spend':'12'}])['promotion_ratio'] is None
    assert totals([{'sales':'-10','spend':'12'}])['promotion_ratio'] is None
    assert totals([{'sales':'1000','spend':'100'}])['promotion_ratio']==0.1


def test_weekly_period_ads_alignment_and_latest_daily_rows(accounts):
    client,_,_,_=accounts;link(client)
    first=commit(client,[[*ROW[:6],'1000',ROW[7]]])
    commit(client,[[*ROW[:6],'2000',ROW[7]]],start='2026-11-08',end='2026-11-14')
    ads=[['2026-11-03',*ADROW[1:8],'100',*ADROW[9:]],['2026-11-10',*ADROW[1:8],'200',*ADROW[9:]],['2026-11-15',*ADROW[1:8],'900',*ADROW[9:]]]
    commit(client,ads,True)
    data=analyze(client)
    assert data['totals']['sales']==3000 and data['totals']['spend']==300
    assert data['totals']['promotion_ratio']==0.1
    assert [t['metrics']['spend'] for t in data['trend']]==[100,200]
    assert [t['ad_rows'] for t in data['trend']]==[1,1]
    assert analyze(client,batch_id=first['id'])['totals']['spend']==100
    commit(client,[['2026-11-03',*ADROW[1:8],'150',*ADROW[9:]]],True)
    assert analyze(client)['totals']['spend']==350
    assert analyze(client,start='2026-11-08',end='2026-11-14')['totals']['promotion_ratio']==0.1
    assert analyze(client,kind='ads',metric='spend')['totals']['spend']==1250


def test_private_ads_do_not_leak_into_weekly_sales(accounts):
    admin,_,_,_=accounts;link(admin);alice,_=member(accounts,'alice')
    sales=commit(alice)
    commit(admin,ads=True,shared=False)
    assert 'spend' not in analyze(alice)['totals']
    assert analyze(alice)['totals']['promotion_ratio'] is None
    assert analyze(admin)['totals']['spend']==5.1
    ads=next(b for b in admin.get(BASE+'/imports').json() if b['kind']=='ads')
    admin.put(BASE+'/imports/'+ads['id']+'/visibility',json={'shared':True})
    assert 'spend' not in analyze(alice)['totals']
    assert analyze(alice,scope='shared')['totals']['spend']==5.1
    assert analyze(admin,owner_id=sales['owner_id'])['totals']['promotion_ratio'] is None


def test_monthly_report_rejected_and_missing_ads_remain_missing(accounts):
    client,_,_,_=accounts;link(client)
    p,settings=preview(client)
    assert client.post(BASE+'/imports/'+p['id']+'/check',json={**settings,'end':'2026-12-01'}).status_code==422
    commit(client)
    assert analyze(client)['trend'][0]['ad_rows']==0
    assert analyze(client)['totals']['promotion_ratio'] is None


def test_ads_not_multiplied_between_parent_rows_or_other_spu(accounts):
    client,_,_,_=accounts;link(client)
    link(client,asin='B000000002',seller_sku='OtherSKU',sales='乙',spu='SPC000002')
    commit(client,[ROW,['PARENT2',*ROW[1:]],['P3','B000000002','OtherSKU',1,1,1,'200',1]])
    commit(client,ads=True)
    assert analyze(client)['totals']['spend']==5.1
    assert 'spend' not in analyze(client,filters={'spu':'SPC000002'})['totals']
    assert 'spend' not in analyze(client,group_by='parent_asin')['totals']
