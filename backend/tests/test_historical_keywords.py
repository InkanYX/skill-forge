import io
import json
from sqlalchemy.orm import Session
from app.sales_analysis import SalesReport,SalesFact
from test_auth import accounts,member
import pytest
from openpyxl import load_workbook
from test_historical_ads import client,ROW,HEADERS,URL,activate,parsed,content


def test_keyword_workspace(client):
    http,engine,folder=client
    rows=[]
    for year in [2023,2024,2025]:
        row=ROW.copy();row[1]=f'{year}-06-01 - {year}-06-30';row[9]='10x12 metal bike tent';rows.append(row+[15,'10x12 Metal Bike Tent',1])
    activate(http,parsed(http,engine,folder,content(rows,HEADERS+['推广商品的销量','商品标题','已售商品数量（推广）'])))
    def query(**opts):
        res=http.post(URL+'/keywords',json=opts)
        assert res.status_code==200,res.text
        return res.json()
    term=rows[0][9];item=query(streak=3)['items'][0]
    assert item['consecutive']==3 and item['halo_share']==.25 and item['direct']==45 and item['score']>0
    assert query(sample=31)['items'][0]['grade']=='待观察'
    assert query(halo_products=True)['halo_products'][0]['hits']==3
    assert query(price=15,product_hint='metal')['summary']['total']==1
    detail=query(detail=term)
    assert detail['cpc']==pytest.approx([.23]*4) and len(detail['annual'])==3
    assert detail['first_order']==['2023-06-01','2023-06-30']
    assert query(tool='calendar')['annual'][-1]['previous']['purchases']==[2,2]
    assert query(tool='attributes')['total']==2 and query(tool='combinations')['items'][0]['purchases']==6
    assert query(tool='launch',q='bike tent')['groups']['核心成交'][0]['name']==term
    assert query(tool='backtest',min_clicks=10,min_orders=2,sample=10)[0]['passed']==1
    body={'currency':'EUR','name':'测试','words':[term,term]}
    saved=http.post(URL+'/word-lists',json=body).json()
    assert saved['count']==1 and query(collection=saved['id'])['summary']['total']==1
    assert http.post(URL+'/word-lists',json={**body,'id':saved['id']}).status_code==409
    assert http.post(URL+'/word-lists',json={**body,'id':saved['id'],'revision':1,'action':'remove'}).json()['count']==0
    assert not query(collection=saved['id'])['items']
    res=http.post(URL+'/keyword-export',json={'selected':[term]})
    assert load_workbook(io.BytesIO(res.content)).active['A2'].value==term
    intent=http.post(URL+'/keyword-question',json={'question':'美国站连续三年成交的 gazebo，ACOS低于30%'}).json()
    assert intent['q']=='gazebo' and intent['streak']==3 and intent['max_acos']==.3 and intent['site']=='US'


def test_personal_lists(accounts):
    http,_,_,_=accounts
    identifier=http.post(URL+'/word-lists',json={'name':'private','words':['bike'],'currency':'EUR'}).json()['id']
    other,_=member(accounts,'kw-member')
    assert other.get(URL+'/word-lists').json()==[]
    assert other.post(URL+'/keywords',json={'collection':identifier}).status_code==404
    assert other.post(URL+'/word-lists',json={'id':identifier,'currency':'EUR','action':'delete','revision':1}).status_code==404
    assert http.post(URL+'/word-lists',json={'id':identifier,'currency':'EUR','action':'settings','revision':1,'assignee':'private','shared':True}).is_success
    shared=other.get(URL+'/word-lists').json()[0]
    assert not shared['mine'] and 'assignee' not in shared['meta'] and shared['words']==['bike']
    assert other.post(URL+'/word-lists',json={'id':identifier,'currency':'EUR','action':'remove','revision':2,'words':['bike']}).status_code==404
    import base64
    payload=other.get(URL+'/word-lists/'+identifier+'/download').content
    assert other.post(URL+'/word-lists',json={'currency':'EUR','name':'copy','upload':base64.b64encode(payload).decode()}).json()['count']==1


def test_depth(client):
    http,engine,folder=client
    rows=[]
    for w in ['10 x 12 gazebo','10×12 gazebo','gazebo 10x12','10 by 12 gazebo','10ft x 12ft gazebo']+[f'metal gazebo {i}' for i in range(10)]:
        r=ROW.copy();r[9]=w;r[12]='AMAZON.COM';r[14]=30;rows.append(r)
    activate(http,parsed(http,engine,folder,content(rows)))
    def check(mode,**kwargs):
        res=http.post(URL+'/keywords',json=dict(insight=mode,marketplaces=['US'],**kwargs))
        assert res.is_success,res.text
        return res.json()
    assert check('变体归组',tag='尺寸')['breakdown'][0]['terms']==5
    assert check('词根钻取',drill=['metal'])['summary']['total']==10
    assert check('商品分布')['breakdown'][0]['share']==1
    assert check('价格带')['breakdown'][0]['label']=='未知'
    assert check('数据质量')['audit'][0]['rows']==15
    data=check('贡献分析');assert data['hit']==12 and data['benchmark']['auto'] and data['items'][0]['interval']
    assert not check('',automatic=False)['benchmark']['auto']
    body={'name':'动态','currency':'EUR','rule':{'tag':'尺寸'}}
    saved=http.post(URL+'/word-lists',json=body).json();assert saved['count']==5
    assert http.post(URL+'/word-lists',json={'id':saved['id'],'revision':1,'currency':'EUR','action':'sync'}).json()['count']==5
    assert not http.get(URL+'/word-lists').json()[0]['meta']['added']


def test_current_report_and_summary(client,monkeypatch):
    http,engine,folder=client
    activate(http,parsed(http,engine,folder,content([ROW])))
    with Session(engine) as s,s.begin():
        s.add(SalesReport(id='r',owner_id='local-preview',author='a',filename='current.xlsx',file_hash='x',kind='ads',status='committed',marketplace='DE',currency='EUR',start='2026-07-01',end='2026-07-31',created_at='',metadata_json='{"sheet":"a"}',payload=json.dumps([{'name':'a','headers':['Search term'],'rows':[{'row':2,'values':['bike tent']}]}])))
        s.add(SalesFact(id='f',import_id='r',identity='test',start='2026-07-01',end='2026-07-01',row_number=2,content='{}',metrics='{"clicks":30,"ad_orders":1,"spend":60,"ad_sales":10}',attribution='{}'))
    assert http.get(URL+'/current-reports').json()[0]['id']=='r'
    data=http.post(URL+'/keywords',json={'tool':'compare','report':'r','sample':10}).json()
    assert '转化下滑' in data['items'][0]['action'] and data['items'][0]['current_cpc']==2
    def model(store,who,system,payload):
        assert payload=={'question':'结果','summary':{'total':1},'items':[]}
        return {'answer':'成功'}
    monkeypatch.setattr('app.category_research.model_json',model)
    assert http.post(URL+'/keyword-summary',json={'question':'结果','summary':{'total':1,'other':2},'items':[]}).json()['answer']=='成功'
