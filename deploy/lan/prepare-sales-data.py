"""Auditable weekly-report cutover. Dry-run by default; never print connection secrets."""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from app.database import UserAccount, database_url, data_directory, make_engine
from app.sales_analysis import SalesFact, SalesReport, build_sales_router
from app.material_registry import dumps, now


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--local-preview',action='store_true')
    args=parser.parse_args()
    if args.local_preview:
        directory=ROOT/'.cache'/'material-preview'
        db_path=directory/'registry-v2.sqlite'
        url='sqlite:///'+db_path.as_posix()
        actor={'id':'local-preview','username':'local-preview','display_name':'本地测试','role':'admin'}
    else:
        from dotenv import dotenv_values
        config=os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV','')
        if not config or not Path(config).is_file():raise RuntimeError('Load common.ps1 before running the deployment cutover.')
        settings=dotenv_values(config)
        directory=data_directory();url=database_url()
        if url!=settings.get('DATABASE_URL') or directory.resolve()!=Path(settings['SKILL_FORGE_DATA_DIR']).resolve():
            raise RuntimeError('Deployment database or data directory does not match the configured target.')
        actor=None
    month=Path('D:/Desktop/BusinessReport-01-12-26.xlsx')
    ad_source=Path('D:/Desktop/商品推广_推广的商品_报告.xlsx')
    if not month.is_file() or not ad_source.is_file():raise RuntimeError('The two authorized original reports are required for exact hash checks.')
    month_hash=hashlib.sha256(month.read_bytes()).hexdigest()
    ad_hash=hashlib.sha256(ad_source.read_bytes()).hexdigest()
    engine=make_engine(url)
    try:
        if not inspect(engine).has_table('sales_reports'):
            print(dumps({'sales_schema':'not_installed','mode':'local' if args.local_preview else 'LAN'}))
            if args.apply:raise RuntimeError('Apply database migrations first.')
            return
        with Session(engine) as session:
            if actor is None:
                admins=list(session.scalars(select(UserAccount).where(UserAccount.role=='admin',UserAccount.is_active==True)))
                if len(admins)!=1:raise RuntimeError('Expected one active administrator to own the authorized source advertisement import.')
                admin=admins[0];actor={'id':admin.id,'username':admin.username,'display_name':admin.display_name,'role':'admin'}
            rows=list(session.scalars(select(SalesReport)))
            targets=[r for r in rows if r.file_hash==month_hash and r.status!='removed']
            ads=[r for r in rows if r.file_hash==ad_hash and r.status=='committed']
            print(dumps({'mode':'local' if args.local_preview else 'LAN','apply':args.apply,
                         'withdraw_monthly':[{'id':r.id,'filename':r.filename,'status':r.status,'start':r.start,'end':r.end} for r in targets],
                         'existing_ad_batches':len(ads),'existing_ad_rows':sum(session.scalar(select(func.count()).select_from(SalesFact).where(SalesFact.import_id==r.id)) for r in ads)}))
            if not args.apply:return
            if args.local_preview:
                backup_path=directory/('before-weekly-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.sqlite')
                with sqlite3.connect(str(db_path)) as source,sqlite3.connect(str(backup_path)) as backup:source.backup(backup)
                print(dumps({'preview_backup':str(backup_path)}))
            for batch in targets:
                metadata=json.loads(batch.metadata_json)
                metadata['withdrawal']={'at':now(),'actor':actor['username'],'reason':'用户要求移除原月度销售报告，改用销售周报；广告保留。','previous_status':batch.status,'previous_shared':batch.shared,'previous_archived':batch.archived}
                batch.metadata_json=dumps(metadata);batch.status='removed';batch.shared=False;batch.archived=True
            session.commit()
        app=FastAPI()
        @app.middleware('http')
        async def maintenance_actor(request,call_next):
            request.state.user=actor
            return await call_next(request)
        app.include_router(build_sales_router(engine,directory))
        with TestClient(app) as client:
            # Transfer only the original advertisement report, owned by the real administrator.
            if not ads:
                response=client.post('/api/sales-analysis/imports/preview',files={'file':(ad_source.name,ad_source.read_bytes())})
                response.raise_for_status();preview=response.json();sheet=preview['sheets'][0]
                settings={**sheet['suggested'],'sheet':sheet['sheet'],'kind':'ads','mapping':sheet['mapping'],'shared':False,'selected_sales':['马鹏龙']}
                if (settings['account'],settings['marketplace'],settings['currency'])!=('AM01849','US','USD'):
                    raise RuntimeError('Unexpected advertisement account/site/currency; source import not committed.')
                response=client.post('/api/sales-analysis/imports/'+preview['id']+'/confirm',json=settings)
                response.raise_for_status();print(dumps({'advertisement_import':response.json()['report']}))
            reports=client.get('/api/sales-analysis/imports').json()
            if any(r['filename']==month.name for r in reports):raise RuntimeError('Monthly report is still visible.')
            result=client.post('/api/sales-analysis/analyze',json={'kind':'ads','metric':'spend'});result.raise_for_status()
            print(dumps({'remaining_visible_reports':len(reports),'advertisement_totals':result.json()['totals'],'monthly_withdrawn':len(targets),'raw_files_preserved':True}))
    finally:engine.dispose()


if __name__=='__main__':main()
