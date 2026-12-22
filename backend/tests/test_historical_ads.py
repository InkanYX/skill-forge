import csv
import io
import json
import threading
import zipfile
from pathlib import Path
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.database import Base,make_engine
from app.main import create_app
from app.historical_ads_models import HistoricalImport,HistoricalAdFact,HistoricalRelation,MAX_FILE,CHUNK_SIZE
from app.historical_ads_parser import records,preview,raw_rows,number,period
from app.historical_ads_worker import process_import,HistoricalAdWorker
from app.historical_ads import conflicts
from test_auth import accounts,member

URL='/api/historical-ads'
HEADERS=['预算货币','日期范围','广告主账户 ID','广告主账户名称','广告组合名称','广告活动编号','广告活动名称','广告组编号','广告组名称','搜索词','推广的商品编号','推广的商品 SKU-Advertised product SKU','推广的商品站点-Advertised product marketplace','展示量','点击量','总成本','购买量','销售额','已售商品数量','销售额（光环）']
ROW=['EUR','2026年6月1日 - 2026年6月30日','="account-1"','店铺','组合','="123456789012345"','SPC000026-测试','group-1','广告组','bike tent','B0CSXKC6B7','sku-1','AMAZON_DE',100,10,'2.30',2,'20.00',2,'5.00']


def content(rows,headers=HEADERS,encoding='utf-8-sig'):
    output=io.StringIO(newline='');writer=csv.writer(output);writer.writerow(headers);writer.writerows(rows)
    return output.getvalue().encode(encoding)


@pytest.fixture
def client(tmp_path):
    engine=make_engine('sqlite:///'+str(tmp_path/'historical.db'))
    Base.metadata.create_all(engine)
    app=create_app(tmp_path/'data',db_url=str(engine.url),start_image_worker=False,enable_auth=False)
    with TestClient(app) as http:yield http,engine,tmp_path/'data'
    engine.dispose()


def upload(client,payload=None,kind='ads',name='report.csv'):
    data=content([ROW]) if payload is None else payload
    begun=client.post(URL+'/imports',json={'filename':name,'size':len(data),'kind':kind})
    assert begun.status_code==201,begun.text
    identifier=begun.json()['id']
    for offset in range(0,len(data),max(1,len(data)//2)):
        result=client.put(URL+'/imports/'+identifier+'/chunk?offset='+str(offset),content=data[offset:offset+max(1,len(data)//2)],headers={'Content-Type':'application/octet-stream'})
        assert result.status_code==200,result.text
    return identifier


def parsed(client,engine,root,payload=None,kind='ads'):
    identifier=upload(client,payload,kind)
    result=client.post(URL+'/imports/'+identifier+'/process',json={})
    assert result.status_code==200,result.text
    process_import(engine,root,identifier)
    batch=client.get(URL+'/imports/'+identifier).json()
    assert batch['status']=='review',batch
    return identifier


def activate(client,identifier,**patch):
    result=client.post(URL+'/imports/'+identifier+'/activate',json={'confirm_period':True,**patch})
    assert result.status_code==200,result.text


def test_chunk_progress_limits_and_source_unchanged(client):
    http,engine,root=client
    assert http.get(URL+'/options').json()['max_file']==MAX_FILE
    assert http.post(URL+'/imports',json={'filename':'large.csv','size':MAX_FILE+1}).status_code==422
    assert http.post(URL+'/imports',json={'filename':'unsafe.xlsm','size':10}).status_code==422
    batch=http.post(URL+'/imports',json={'filename':'small.csv','size':10}).json();id=batch['id']
    put=lambda offset,data:http.put(URL+'/imports/'+id+'/chunk?offset='+str(offset),content=data,headers={'Content-Type':'application/octet-stream'})
    assert put(0,b'1234').json()['received']==4
    assert put(0,b'1234').status_code==409
    assert put(4,b'1234567').status_code==413
    assert put(4,b'123456').json()['status']=='ready'
    assert (root/'historical-ads'/(id+'.csv')).read_bytes()==b'1234123456'
    assert http.put(URL+'/imports/'+id+'/chunk?offset=10',content=b'x'*(CHUNK_SIZE+1),headers={'Content-Type':'application/octet-stream'}).status_code==413


def test_import_analytics_ratios_cross_month_and_duplicate(client):
    http,engine,root=client
    first=[*ROW];first[1]='2026年6月1日 - 2026年6月15日'
    second=[*ROW];second[9]='  Bike   Tent ';second[13:19]=[900,10,'7.70',1,'30.00',1]
    second[1]='2026年6月16日 - 2026年6月30日'
    cross=[*ROW];cross[1]='2026年6月1日 - 2026年7月4日';cross[9]='B0CSXKC6B7'
    identifier=parsed(http,engine,root,content([first,second,cross]))
    # Review data never leaks into dashboards.
    assert http.post(URL+'/analyze',json={}).json()['rows']==0
    activate(http,identifier)
    data=http.post(URL+'/analyze',json={}).json()
    assert data['rows']==3 and data['total']==2 and data['cross_month_rows']==1
    assert data['totals']['spend']==12.3 and data['totals']['sales']==70
    assert data['totals']['ctr']==pytest.approx(30/1100)
    assert data['trend'][0]['metrics']['spend']==10
    assert data['items'][0]['metrics']['acos']==.2
    assert http.post(URL+'/analyze',json={'term_kind':'asin'}).json()['rows']==1
    assert http.post(URL+'/analyze',json={'start':'2026-06-01','end':'2026-06-30'}).json()['rows']==2
    assert http.post(URL+'/analyze',json={'currency':'USD'}).json()['rows']==0
    again=upload(http,content([first,second,cross]));http.post(URL+'/imports/'+again+'/process',json={});process_import(engine,root,again)
    assert http.get(URL+'/imports/'+again).json()['status']=='duplicate'
    assert http.post(URL+'/analyze',json={}).json()['rows']==3


def test_invalid_rows_require_explicit_acceptance_and_keep_original(client):
    http,engine,root=client
    invalid=[*ROW];invalid[15]='NaN'
    identifier=parsed(http,engine,root,content([ROW,invalid]))
    batch=http.get(URL+'/imports/'+identifier).json()
    assert batch['rows']==1 and batch['rejected']==1 and batch['summary']['errors'][0]['row']==3
    assert http.post(URL+'/imports/'+identifier+'/activate',json={'confirm_period':True}).status_code==422
    activate(http,identifier,accept_rejected=True)
    original=http.get(URL+'/imports/'+identifier+'/file')
    assert original.content==content([ROW,invalid])


def test_overlap_requires_atomic_explicit_replacement_and_archive_restore(client):
    http,engine,root=client
    old=parsed(http,engine,root);activate(http,old)
    changed=[*ROW];changed[15]='3.00'
    new=parsed(http,engine,root,content([changed]))
    result=http.post(URL+'/imports/'+new+'/activate',json={'confirm_period':True})
    assert result.status_code==409 and result.json()['detail']['conflicts'][0]['id']==old
    activate(http,new,replace_ids=[old])
    assert http.get(URL+'/imports/'+old).json()['status']=='archived'
    assert http.post(URL+'/analyze',json={}).json()['totals']['spend']==3
    http.post(URL+'/imports/'+new+'/archive',json={})
    activate(http,old)
    assert http.post(URL+'/analyze',json={}).json()['totals']['spend']==2.3


def test_independent_relations_dates_conflicts_and_candidates(client):
    http,engine,root=client
    identifier=parsed(http,engine,root);activate(http,identifier)
    facts=lambda:http.get(URL+'/facts',params={'batch_id':identifier}).json()['items'][0]
    assert facts()['relation']['status']=='unmatched' and facts()['relation']['hints']==['SPC000026']
    headers=['广告主账户 ID','站点','ASIN','Seller SKU','SPU料号','产品名称','品类','开始日期','结束日期']
    relation=['account-1','DE','B0CSXKC6B7','sku-1','HISTORY001','帐篷','户外','2026-01-01','2026-12-31']
    first=parsed(http,engine,root,content([relation],headers),kind='relations');activate(http,first)
    assert facts()['relation']['spu']=='HISTORY001'
    other=[*relation];other[4]='HISTORY002'
    second=parsed(http,engine,root,content([other],headers),kind='relations');activate(http,second)
    assert facts()['relation']['status']=='conflict'
    assert http.get(URL+'/relations').json()['total']==2
    with Session(engine) as session:
        from app.material_registry import MaterialRecord
        assert session.scalar(select(func.count()).select_from(MaterialRecord))==0
    http.delete(URL+'/imports/'+second)
    assert facts()['relation']['spu']=='HISTORY001'


def test_owner_isolation_and_origin_rejection(accounts):
    admin,app,engine,root=accounts
    identifier=parsed(admin,engine,root);activate(admin,identifier)
    other,_=member(accounts,'history-user')
    assert other.get(URL+'/imports').json()['total']==0
    assert other.get(URL+'/imports/'+identifier).status_code==404
    assert other.get(URL+'/imports/'+identifier+'/file').status_code==404
    assert other.get(URL+'/facts',params={'batch_id':identifier}).status_code==404
    assert other.post(URL+'/imports/'+identifier+'/activate',json={'confirm_period':True}).status_code==404
    assert other.post(URL+'/analyze',json={}).json()['rows']==0
    assert admin.get(URL+'/options',headers={'Origin':'https://unknown.example'}).status_code==403


def test_gb_csv_missing_metrics_and_scientific_id(tmp_path):
    path=tmp_path/'report.csv';path.write_bytes(content([ROW],encoding='gb18030'))
    rows=list(records(path,{},'ads'));assert rows[0][1]['campaign']=='SPC000026-测试'
    assert rows[0][1]['account']=='account-1' and rows[0][1]['campaign_id']=='123456789012345'
    bad=[*ROW];bad[5]='2.05E+14';bad[15]=''
    path.write_bytes(content([bad]));assert '科学计数法' in list(records(path,{},'ads'))[0][2]
    with pytest.raises(ValueError):number('NaN')
    with pytest.raises(ValueError):number('1.5',True)
    with pytest.raises(ValueError):period({'period':'2026年6月'})


def test_xlsx_disk_shared_strings_sparse_cells_and_sheet_selection(tmp_path):
    from openpyxl import Workbook
    path=tmp_path/'ads.xlsx';book=Workbook();sheet=book.active;sheet.title='广告';sheet.append(HEADERS);sheet.append(ROW[:-1]);book.save(path)
    assert preview(path,{},'ads')['missing']==[]
    row=list(records(path,{},'ads'))[0]
    assert not row[2] and row[1]['campaign_id']=='123456789012345'
    # Exercise a shared string instead of only openpyxl inline strings.
    target=tmp_path/'shared.xlsx'
    with zipfile.ZipFile(path) as src,zipfile.ZipFile(target,'w') as dst:
        for item in src.infolist():
            data=src.read(item.filename)
            if item.filename=='xl/worksheets/sheet1.xml':
                data=data.replace(b'<c r="A2" t="inlineStr"><is><t>EUR</t></is></c>',b'<c r="A2" t="s"><v>0</v></c>')
            dst.writestr(item,data)
        dst.writestr('xl/sharedStrings.xml','<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>EUR</t></si></sst>')
    assert list(records(target,{},'ads'))[0][1]['currency']=='EUR'
    assert not list(tmp_path.glob('ha-strings-*'))
    book.create_sheet('第二张');book.save(path)
    with pytest.raises(ValueError,match='多个工作表'):preview(path,{},'ads')
    assert preview(path,{'sheet':'广告'},'ads')['missing']==[]
    book['广告']['A2']='=1+1';book.save(path)
    with pytest.raises(ValueError,match='公式'):preview(path,{'sheet':'广告'},'ads')


def test_5000_rows_batched_and_interrupted_retry(client):
    http,engine,root=client
    identifier=upload(http,content([ROW]*5001));http.post(URL+'/imports/'+identifier+'/process',json={})
    stop=threading.Event();stop.set();process_import(engine,root,identifier,stop)
    assert http.get(URL+'/imports/'+identifier).json()['status']=='interrupted'
    http.post(URL+'/imports/'+identifier+'/process',json={});process_import(engine,root,identifier)
    batch=http.get(URL+'/imports/'+identifier).json()
    assert batch['rows']==5001 and batch['status']=='review'
    with Session(engine) as session:assert session.scalar(select(func.count()).select_from(HistoricalAdFact).where(HistoricalAdFact.import_id==identifier))==5001


def test_multi_sheet_preview_lists_choices_and_no_extrapolated_sales(client):
    http,engine,root=client
    from openpyxl import Workbook
    out=io.BytesIO();book=Workbook();book.active.title='first';book.active.append(HEADERS);book.active.append(ROW);book.create_sheet('second');book.save(out)
    identifier=upload(http,out.getvalue(),name='multi.xlsx')
    result=http.post(URL+'/imports/'+identifier+'/preview',json={}).json()
    assert result['sheets']==['first','second'] and result['missing']
    assert http.post(URL+'/imports/'+identifier+'/process',json={'sheet':'first'}).status_code==200
    process_import(engine,root,identifier);activate(http,identifier)
    assert http.post(URL+'/analyze',json={}).json()['totals']['sales']==20 # no extra halo sales


def test_restart_recovers_processing_without_auto_publishing(client):
    http,engine,root=client
    identifier=upload(http)
    with Session(engine) as session,session.begin():session.get(HistoricalImport,identifier).status='processing'
    worker=HistoricalAdWorker(engine,root);worker.start();worker.stop()
    assert http.get(URL+'/imports/'+identifier).json()['status']=='interrupted'


def test_historical_migration_roundtrip(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    url='sqlite:///'+(tmp_path/'migration.db').as_posix();config.attributes['database_url']=url
    command.upgrade(config,'head');engine=make_engine(url)
    assert {'historical_ad_imports','historical_ad_facts','historical_ad_relations'}<=set(inspect(engine).get_table_names())
    assert {v['name'] for v in inspect(engine).get_columns('historical_ad_facts')}==set(HistoricalAdFact.__table__.columns.keys())
    command.downgrade(config,'0039_monitor_discovery')
    assert 'historical_ad_facts' not in inspect(engine).get_table_names()
    command.upgrade(config,'head');engine.dispose()


def test_xlsx_streams_many_rows_without_retaining_sheet_tree(tmp_path):
    from openpyxl import Workbook
    path=tmp_path/'many.xlsx';book=Workbook(write_only=True);sheet=book.create_sheet('data');sheet.append(HEADERS)
    for _ in range(3001):sheet.append(ROW)
    book.save(path)
    count=0
    for line,value,error in records(path,{},'ads'):
        assert not error and value['term']=='bike tent'
        count+=1
    assert count==3001
    assert not list(tmp_path.glob('ha-strings-*'))


def test_filename_shop_and_missing_account_site_preserve_rows_and_originals(client):
    from app.historical_ads_parser import store_from_filename
    assert store_from_filename('1108-2020-2026.csv')=='1108'
    assert store_from_filename('vcd-2020-2026.xlsx')=='vcd'
    http,engine,root=client
    row=[*ROW];row[2]='';row[12]=''
    identifier=upload(http,content([row]),name='1108-2020-2026.csv')
    assert http.get(URL+'/imports/'+identifier).json()['store']=='1108'
    assert http.post(URL+'/imports/'+identifier+'/process',json={}).status_code==200
    process_import(engine,root,identifier)
    batch=http.get(URL+'/imports/'+identifier).json()
    assert batch['rows']==1 and batch['rejected']==0
    activate(http,identifier)
    assert http.get(URL+'/options').json()['stores']==['1108']
    item=http.post(URL+'/analyze',json={'stores':['1108']}).json()['items'][0]
    assert item['store']=='1108' and item['account']=='1108' and item['marketplace']=='UNSPECIFIED'
    detail=http.get(URL+'/facts',params={'batch_id':identifier}).json()
    assert detail['headers']==HEADERS and detail['items'][0]['details']['2']==''
    assert detail['items'][0]['details']['12']=='' and detail['items'][0]['details']['19']=='5.00'


def test_missing_account_site_columns_and_explicit_defaults(tmp_path):
    path=tmp_path/'vcd-2020-2026.csv'
    headers=[v for i,v in enumerate(HEADERS) if i not in (2,12)]
    row=[v for i,v in enumerate(ROW) if i not in (2,12)]
    path.write_bytes(content([row],headers))
    assert preview(path,{},'ads')['missing']==[]
    value=list(records(path,{'store':'vcd','default_marketplace':'AMAZON_US'},'ads'))[0][1]
    assert value['account']=='vcd' and value['marketplace']=='US'


def test_shop_multiselect_and_complete_snapshots_do_not_double_count(client):
    http,engine,root=client
    ids=[]
    for shop,site in [('1108','AMAZON_DE'),('vcd','AMAZON_FR'),('third','AMAZON_UK')]:
        row=[*ROW];row[12]=site
        identifier=upload(http,content([row]),name=shop+'-2020-2026.csv')
        http.post(URL+'/imports/'+identifier+'/process',json={});process_import(engine,root,identifier)
        activate(http,identifier);ids.append(identifier)
    result=http.post(URL+'/analyze',json={'stores':['1108','vcd'],'marketplaces':['DE','FR'],'batch_ids':ids[:2],
        'accounts':['account-1'],'term_kinds':['text','asin']}).json()
    assert result['rows']==2 and result['totals']['spend']==4.6 and result['total']==2
    assert {v['store'] for v in result['items']}=={'1108','vcd'}
    assert http.post(URL+'/analyze',json={'term_kinds':['bad']}).status_code==422
    row=[*ROW];row[15]='9.50'
    newer=upload(http,content([row]),name='1108-2020-2027.csv')
    http.post(URL+'/imports/'+newer+'/process',json={});process_import(engine,root,newer)
    assert http.post(URL+'/imports/'+newer+'/activate',json={'confirm_period':True}).status_code==409
    activate(http,newer,replace_ids=[ids[0]])
    assert http.post(URL+'/analyze',json={'stores':['1108']}).json()['totals']['spend']==9.5
    assert http.post(URL+'/analyze',json={'stores':['vcd']}).json()['totals']['spend']==2.3


def test_existing_active_batch_can_reprocess_missing_rows_without_reupload(client):
    http,engine,root=client
    row=[*ROW];row[2]='';row[12]=''
    identifier=parsed(http,engine,root,content([ROW,row]));activate(http,identifier)
    assert http.post(URL+'/imports/'+identifier+'/preview',json={}).status_code==200
    assert http.post(URL+'/imports/'+identifier+'/process',json={'store':'revised','default_marketplace':'FR'}).status_code==200
    assert http.post(URL+'/analyze',json={}).json()['rows']==0
    process_import(engine,root,identifier)
    batch=http.get(URL+'/imports/'+identifier).json()
    assert batch['rows']==2 and batch['rejected']==0
    activate(http,identifier)
    assert http.post(URL+'/analyze',json={'stores':['revised'],'marketplaces':['FR']}).json()['rows']==1


def test_analysis_cache_invalidation_and_empty_pages_keep_total(client):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    http,engine,root=client
    identifier=parsed(http,engine,root);activate(http,identifier)
    calls=[]
    def observe(conn,cursor,statement,parameters,context,many):
        if str(conn.engine.url)==str(engine.url) and 'sum(' in statement and 'historical_ad_facts.impressions' in statement:calls.append(statement)
    event.listen(Engine,'before_cursor_execute',observe)
    try:
        first=http.post(URL+'/analyze',json={}).json();count=len(calls)
        assert first['rows']==1 and count==3
        assert http.post(URL+'/analyze',json={}).json()==first and len(calls)==count
        second=http.post(URL+'/analyze',json={'page':2}).json()
        assert second['items']==[] and second['total']==1 and second['rows']==1
        http.post(URL+'/imports/'+identifier+'/archive',json={})
        assert http.post(URL+'/analyze',json={}).json()['rows']==0
    finally:event.remove(Engine,'before_cursor_execute',observe)
