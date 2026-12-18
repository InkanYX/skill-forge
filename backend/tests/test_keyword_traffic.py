import copy
from datetime import datetime, timezone

import pytest

from app.keyword_traffic import keyword_metrics, validate_traffic_result
from app.keyword_rankings import normalize
from app.keyword_trends import TrendInput, process_trend_one, recover_trends
from app.sellersprite import ResearchError
from app.xiyou_keyword_positions import adapt
from test_auth import accounts, member
from test_keyword_rankings import submit as create_snapshot, ASIN
from test_keyword_trends import Fake, path, submit
from test_xiyou_keyword_positions import response as keyword_response, CONFIG


def response(kind):
    if kind == 'traffic_summary':
        entity = {'asin': ASIN, 'country':'US', 'organicTraffic':183, 'advertisingTraffic':55, 'totalTraffic':238,
            'organicSearchTermCount':22, 'advertisingSearchTermCount':4, 'previous7DaysOrganicTraffic':1000,
            'previous7DaysAdvertisingTraffic':100, 'previous7DaysTotalTraffic':1100, 'organicTrafficRatio':183/238,
            'advertisingTrafficRatio':55/238, 'organicTrafficGrowthRate':-.817, 'advertisingTrafficGrowthRate':-.45,
            'totalTrafficGrowthRate':-.7836}
        data = {'entities':[entity]}
    elif kind == 'traffic':
        data = {'asin':ASIN, 'country':'US', 'dateRangeNotice':'仅返回有覆盖的日期', 'trends':[{
            'date':'2026-11-25', 'summaryTraffic':{'organic':183,'advertising':55},
            'positionTraffic':{'or':183,'sp':0,'sb':13,'sbv':42,'ac':0,'oor':0,'sor':0}}]}
    else:
        data = {'dateRangeNotice':'来源日快照', 'entities':[{'asin':ASIN,'country':'US','cycle':'daily','trends':[{
            'cycleDate':{'startDate':'2026-11-25','endDate':'2026-11-25'},
            'summary':[{'position':'all','count':26}], 'positions':[{'position':'or','count':22}],
            'rankTier':[{'tier':'head','count':0},{'tier':'midTail','count':10},{'tier':'longTail','count':16}],
            'organicTrafficAcquisitionRateTier':[{'tier':'tier1','count':0},{'tier':'tier4','count':22},{'tier':'tierNone','count':4}]}]}]}
    return {'status':200,'cost_credits':0 if kind == 'keyword_counts' else 1,'data':data}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr('app.keyword_rankings.shared_key',lambda:'fake')
    monkeypatch.setattr('app.keyword_trends.xiyou_key',lambda:'fake')
    Fake.calls, Fake.failure, Fake.result = [], None, None


@pytest.mark.parametrize('kind', ['traffic_summary','traffic','keyword_counts'])
def test_collection_routing_durable_cost_cache_and_team_access(accounts, kind):
    admin,_,engine,_=accounts
    alice,_=member(accounts,'traffic-alice');bob,_=member(accounts,'traffic-bob')
    snapshot=create_snapshot(alice).json()
    value=submit(alice,snapshot,kind=kind).json()
    Fake.result=response(kind)
    assert process_trend_one(engine,Fake) and not process_trend_one(engine,Fake)
    view=bob.get(path(snapshot)).json()['items'][0]
    assert view['status']=='succeeded' and view['result']==Fake.result['data']
    assert view['cost_credits']==Fake.result['cost_credits']
    assert submit(alice,snapshot,kind=kind).json()['id']==value['id']
    assert submit(bob,snapshot,kind=kind).status_code==404
    assert admin.get(path(snapshot)).status_code==200
    name,args=Fake.calls[0]
    assert name=={'traffic_summary':'get_asin_traffic','traffic':'get_asin_traffic_trends','keyword_counts':'get_asin_keyword_count_trends'}[kind]
    assert args['country']=='US' and args['user_task'].startswith('关键词排名')
    if kind=='traffic': assert args['asin']==ASIN and args['start_date']=='2026-11-20'
    else: assert args['asins']==[ASIN] and 'asin' not in args
    assert ('start_date' in args)==(kind!='traffic_summary')
    if kind=='traffic_summary': assert value['start_date']==value['end_date']==datetime.now(timezone.utc).date().isoformat()


def test_traffic_errors_preserve_cost_and_uncertain_cannot_be_resubmitted(accounts):
    client,_,engine,_=accounts;snapshot=create_snapshot(client).json()
    value=submit(client,snapshot,kind='traffic').json()
    Fake.result=response('traffic');Fake.result['data']['asin']='B099999999'
    process_trend_one(engine,Fake)
    view=client.get(path(snapshot)).json()['items'][0]
    assert view['status']=='unknown' and view['cost_credits']==1 and view['result'] is None
    assert submit(client,snapshot,kind='traffic',refresh=True).json()['id']==value['id']
    assert len(Fake.calls)==1


@pytest.mark.parametrize('kind',['traffic','keyword_counts'])
def test_duplicate_days_and_out_of_range_or_wrong_scope_are_rejected(kind):
    data=response(kind)['data'];params={'asin':ASIN,'country':'US','kind':kind,'start_date':'2026-11-20','end_date':'2026-11-30'}
    entity=data if kind=='traffic' else data['entities'][0]
    validate_traffic_result(data,params)
    entity['trends'].append(copy.deepcopy(entity['trends'][0]))
    with pytest.raises(ResearchError): validate_traffic_result(data,params)
    entity['trends'].pop()
    if kind=='traffic': entity['trends'][0]['date']='2026-10-01'
    else: entity['trends'][0]['cycleDate']['startDate']='2026-10-01'
    with pytest.raises(ResearchError): validate_traffic_result(data,params)


def test_empty_source_is_valid_and_zero_is_not_missing():
    params={'asin':ASIN,'country':'US','kind':'traffic_summary'}
    validate_traffic_result({'entities':[]},params)
    data=response('traffic_summary')['data']
    data['entities'][0]['totalTrafficGrowthRate']='NaN'
    validate_traffic_result(data,params)
    data['entities'][0]['organicTraffic']=True
    with pytest.raises(ResearchError): validate_traffic_result(data,params)


def test_existing_saved_raw_keyword_metrics_need_no_paid_refetch():
    raw=keyword_response();row=raw['data']['list'][0]
    row.update(searchTermZh='车棚',searchTermDiffState='entry')
    row['trafficSummary'].update(traffic={'total':238,'organic':183,'advertising':55,'totalGrowthRate':'-0.9458'},
        trafficAcquisitionRate={'total':'1.5','organic':'0','advertising':None})
    saved=adapt(raw,CONFIG,0)
    first=normalize(saved,ASIN)[0]
    assert first['traffic_score']==238 and first['organic_acquisition_rate']==0
    assert first['acquisition_rate']==1.5 and first['traffic_growth']==-.9458 and first['keyword_zh']=='车棚'
    assert first['traffic_share']==.414894
    assert first['advertising_acquisition_rate'] is None
    invalid=keyword_metrics({'trafficSummary':{'traffic':{'total':True,'organic':'NaN','advertising':-1},'trafficAcquisitionRate':{'total':'Infinity'}}})
    assert all(invalid[k] is None for k in ('traffic_score','organic_score','advertising_score','acquisition_rate'))
    saved.pop('raw')
    assert normalize(saved,ASIN)[0]['traffic_share']==.414894
