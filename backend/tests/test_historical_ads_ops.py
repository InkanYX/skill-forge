import pytest
from test_historical_ads import client, ROW, HEADERS, URL, content, parsed, activate
from app.historical_ads_ops import tokens


def run(http,**opts):
    response=http.post(URL+'/operations',json=opts)
    assert response.status_code==200,response.text
    return response.json()


def test_intersect_and_complete(client):
    http,engine,folder=client
    rows=[]
    for n,(period,orders) in enumerate([('2025-12-29 - 2026-01-04',6),('2026-01-01',2),('2026-02-18',10)]):
        row=ROW.copy();row[1]=period;row[16]=orders;row[5]=str(n);rows.append(row)
    activate(http,parsed(http,engine,folder,content(rows)))
    data=run(http,cycle='month',start='2026-01-01',end='2026-02-28')
    jan,feb=data['points']
    assert jan['raw']['purchases']==[2,8] and feb['raw_change']=='明确增长'
    assert data['overall']['raw']['purchases']==[12,18]
    assert run(http,cycle='custom',start='2026-01-03',end='2026-01-03')['overall']['raw']['clicks']==[0,10]
    assert not run(http,asin='B000000000')['points']
    for cycle in ['dynamic','opsQuarter','opsHalf','opsYear','quarter','half','year']:
        data=run(http,cycle=cycle)
        assert sum(p['days'] for p in data['points'])==52
        assert data['overall']['raw']['purchases']==[18,18]
    assert http.post(URL+'/operations',json={'start':'2026-15-12'}).status_code==422


def test_terms_and_products(client):
    http,engine,folder=client
    other=ROW.copy();other[9]='bike bike cover';other[10]='B012345678';other[16]=other[17]=other[19]=0
    activate(http,parsed(http,engine,folder,content([ROW+[15],ROW+[15],other+[0]],HEADERS+['推广商品的销量'])))
    assert run(http)['overall']['safe']['purchases']==[2,2]
    assert run(http)['overall']['raw']['purchases']==[4,4]
    row=run(http,view='terms',raw=False,segment='efficient')['items'][0]
    assert row['direct']==15 and row['halo']==5 and row['direct_acos']==pytest.approx(2.3/15)
    assert run(http,view='terms',root='cover')['total']==1
    assert run(http,view='terms',asin='b012345678')['items'][0]['name']=='bike bike cover'
    assert run(http,view='products',min_cvr=.1)['total']==1
    assert run(http,view='negative')['items'][0]['zero_probability']==pytest.approx(.95**10)
    assert run(http,view='waste')['items'][0]['gap']==pytest.approx(2.3)
    assert run(http,view='roots',raw=False)['items'][0]['clicks']==20
    assert tokens('mosquito netting 10 x 12','attribute')=={'防蚊网','10x12'}
    assert run(http,view='terms',batch_ids=['other'])['total']==0


def test_negative_candidate_does_not_ignore_possible_boundary_orders(client):
    http,engine,folder=client
    zero=ROW.copy();zero[1]='2026-06-12';zero[16]=zero[17]=0
    activate(http,parsed(http,engine,folder,content([ROW,zero])))
    assert run(http,view='negative',start='2026-06-11')['total']==0
