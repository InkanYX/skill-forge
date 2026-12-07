"""Loopback-only preview using a separate database and the supplied source files.

Run with the backend Python from backend/: python scripts/material_preview.py
"""
import json
import os
import sys
from pathlib import Path

import uvicorn
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.database import Base, make_engine
from app.main import create_app

ROOT=Path(__file__).resolve().parents[2]
DIRECTORY=ROOT/'.cache'/'material-preview'


def make_preview():
    os.environ['SKILL_FORGE_ALLOWED_ORIGINS']='http://127.0.0.1:5182,http://localhost:5182,http://127.0.0.1:5183,http://localhost:5183'
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    url='sqlite:///'+(DIRECTORY/'registry-v2.sqlite').as_posix()
    engine=make_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    app=create_app(data_dir=DIRECTORY,db_url=url,enable_auth=False,enable_standard=False,start_image_worker=False)

    @app.middleware('http')
    async def local_preview_identity(request,call_next):
        if request.url.path=='/api/auth/me':
            return JSONResponse({'setup_required':False,'user':{'id':'local-preview','username':'local-preview','display_name':'本地预览','role':'admin','must_change_password':False}})
        return await call_next(request)

    # This helper is never imported by the production application.
    with TestClient(app) as client:
        existing=client.get('/api/material-registry/imports').json()
        committed={b['filename'] for b in existing if b['status']=='committed'}
        paths=[Path('D:/Desktop/sales_143_cleaned.xlsx'),Path('D:/Desktop/sales_144_cleaned.xlsx'),*sorted(Path('D:/Desktop/对应规则').glob('*.xlsx'))]
        for path in paths:
            if path.name in committed: continue
            if not path.is_file(): raise RuntimeError('Source file is unavailable: '+path.name)
            preview=client.post('/api/material-registry/imports/preview',files={'file':(path.name,path.read_bytes())})
            if preview.status_code!=200: raise RuntimeError('Source preview failed: '+path.name)
            data=preview.json()
            response=client.post('/api/material-registry/imports/'+data['id']+'/confirm',json={'sheets':[{k:s[k] for k in ('name','kind','mapping')} for s in data['sheets']]})
            if response.status_code!=200: raise RuntimeError('Source import failed: '+path.name)
            print(json.dumps({'filename':path.name,**response.json()},ensure_ascii=True))
        print(json.dumps(client.get('/api/material-registry/counts').json(),ensure_ascii=True))
    return app


if __name__=='__main__':
    uvicorn.run(make_preview(),host='127.0.0.1',port=8012,access_log=False)
