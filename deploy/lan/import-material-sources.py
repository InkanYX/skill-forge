"""Import the authorized source workbooks into the configured LAN registry.

Run after common.ps1 loads the deployment environment and migrations complete.
Uses an in-process maintenance router; never exposes an unauthenticated server.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from app.database import database_url, data_directory, make_engine
from app.material_registry import MaterialImport, MaterialRecord, build_material_router


def main():
    config = os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV')
    if not config or not Path(config).is_file():
        raise RuntimeError('Load the LAN deployment environment first.')
    settings = dotenv_values(config)
    if database_url() != settings.get('DATABASE_URL') or data_directory().resolve() != Path(settings['SKILL_FORGE_DATA_DIR']).resolve():
        raise RuntimeError('The database or data directory does not match the LAN configuration.')
    sources = [Path('D:/Desktop/sales_143_cleaned.xlsx'), Path('D:/Desktop/sales_144_cleaned.xlsx')]
    sources += sorted(Path('D:/Desktop/对应规则').glob('*.xlsx'))
    if len(sources) != 6 or not all(path.is_file() for path in sources):
        raise RuntimeError('The six authorized source workbooks are not all available.')
    engine = make_engine(database_url())
    try:
        app = FastAPI()

        @app.middleware('http')
        async def maintenance_actor(request, call_next):
            request.state.user = {'username':'局域网部署导入', 'role':'admin'}
            return await call_next(request)

        app.include_router(build_material_router(engine, data_directory()))
        with TestClient(app) as client:
            for path in sources:
                raw = path.read_bytes()
                with Session(engine) as session:
                    existing = session.scalar(select(MaterialImport.id).where(
                        MaterialImport.file_hash == hashlib.sha256(raw).hexdigest(),
                        MaterialImport.status == 'committed'))
                if existing:
                    print(json.dumps({'file':path.name, 'status':'already_imported'}, ensure_ascii=False))
                    continue
                response = client.post('/api/material-registry/imports/preview',files={'file':(path.name,raw)})
                if response.status_code != 200:
                    raise RuntimeError('Could not preview source: '+path.name)
                preview = response.json()
                response = client.post('/api/material-registry/imports/'+preview['id']+'/confirm',json={
                    'sheets':[{k:s[k] for k in ('name','kind','mapping')} for s in preview['sheets']]})
                if response.status_code != 200:
                    raise RuntimeError('Could not import source: '+path.name)
                report = response.json()
                print(json.dumps({'file':path.name, **report}, ensure_ascii=False))
                if report['invalid']:
                    raise RuntimeError('Import contains unresolved rows; inspect the report before continuing.')
            counts = client.get('/api/material-registry/counts').json()
            print(json.dumps({'counts':counts},ensure_ascii=False))
            for department, expected in [('销售143部',1992),('销售144部',2628)]:
                with Session(engine) as session:
                    actual = session.scalar(select(func.count()).select_from(MaterialRecord).where(
                        MaterialRecord.kind=='links',MaterialRecord.department==department,MaterialRecord.deleted==False))
                if actual < expected: raise RuntimeError('Source relationship count is incomplete.')
            result = client.get('/api/material-registry/records',params={'kind':'links','series':'车篷','limit':1})
            if result.status_code != 200 or not result.json()['total']:
                raise RuntimeError('Product classification association verification failed.')
            print(json.dumps({'product_dimension_check':'passed','carport_links':result.json()['total']}))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
