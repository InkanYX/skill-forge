"""Bounded-memory import benchmark using generated, isolated CSV data."""
import csv
import json
from pathlib import Path
import sys
import time
import tracemalloc
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'backend'))


def main():
    from sqlalchemy import func,select
    from sqlalchemy.orm import Session
    from app.database import Base,make_engine
    from app.historical_ads_models import HistoricalImport,HistoricalAdFact
    from app.historical_ads_worker import now,source_path,process_import
    count=int(sys.argv[1]) if len(sys.argv)>1 else 100000
    folder=ROOT/'.cache'/('historical-ads-volume-'+uuid4().hex[:10]);folder.mkdir()
    engine=make_engine('sqlite:///'+(folder/'test.db').as_posix());Base.metadata.create_all(engine)
    batch=HistoricalImport(id=str(uuid4()),owner_id='synthetic-volume',filename='synthetic.csv',kind='ads',size=1,received=1,
        status='queued',file_hash='',rows=0,rejected=0,settings='{}',summary='{}',error='',created_at=now(),updated_at=now())
    path=source_path(folder,batch);path.parent.mkdir()
    with open(path,'w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['预算货币','日期范围','广告主账户 ID','广告主账户名称','广告活动编号','广告活动名称','广告组编号','广告组名称','搜索词',
            '推广的商品编号','推广的商品 SKU-Advertised product SKU','推广的商品站点-Advertised product marketplace','展示量','点击量','总成本','购买量','销售额','已售商品数量'])
        for index in range(count):
            writer.writerow(['EUR','2026年6月1日 - 2026年6月30日','synthetic-account','Synthetic account','123456789012345',
                'SPC000026-Campaign','group-1','Group','bike tent '+str(index%200),'B0CSXKC6B7','sku-1','AMAZON_DE',100,10,'2.30',2,'20.00',2])
    batch.size=batch.received=path.stat().st_size
    identifier=batch.id
    with Session(engine) as session,session.begin():session.add(batch)
    tracemalloc.start();started=time.monotonic();process_import(engine,folder,identifier)
    _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    with Session(engine) as session:
        result=session.get(HistoricalImport,identifier)
        assert result.status=='review' and result.rows==count and result.rejected==0,(result.status,result.error,result.rows)
        assert session.scalar(select(func.count()).select_from(HistoricalAdFact))==count
        assert float(session.scalar(select(func.sum(HistoricalAdFact.spend))))==round(count*2.3,2)
    assert peak<128*1024**2,'Import buffering exceeded the benchmark memory budget.'
    print(json.dumps({'rows':count,'file_mib':round(path.stat().st_size/1024**2,2),'peak_python_mib':round(peak/1024**2,2),
        'elapsed_seconds':round(time.monotonic()-started,2),'status':'passed','isolated_directory':str(folder)}))
    engine.dispose()


if __name__=='__main__':main()
