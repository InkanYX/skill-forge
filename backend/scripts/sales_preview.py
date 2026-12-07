"""Isolated loopback sales preview; never use this auth-disabled runner for deployment."""
import json
from pathlib import Path
import uvicorn
from fastapi.testclient import TestClient
from material_preview import make_preview
from app.sales_analysis import MATCHING_VERSION


def make_sales_preview():
    app=make_preview()
    with TestClient(app) as client:
        batches=client.get('/api/sales-analysis/imports').json()
        for batch in batches:
            if batch['status']=='committed' and batch['report'].get('matching_version')!=MATCHING_VERSION:
                response=client.post('/api/sales-analysis/imports/'+batch['id']+'/rematch',json={})
                response.raise_for_status()
                print(json.dumps({'rematched':batch['filename'],**response.json()},ensure_ascii=True),flush=True)
        committed={b['filename'] for b in batches if b['status']=='committed'}
        for filename in ('商品推广_推广的商品_报告.xlsx',):
            if filename in committed:continue
            path=Path('D:/Desktop')/filename
            response=client.post('/api/sales-analysis/imports/preview',files={'file':(filename,path.read_bytes())})
            response.raise_for_status();preview=response.json();sheet=preview['sheets'][0]
            settings={**sheet['suggested'],'sheet':sheet['sheet'],'kind':sheet['kind'],'mapping':sheet['mapping'],'shared':False,'selected_sales':['马鹏龙']}
            # Registry exact matches infer account/site. Currency is the report or site suggestion.
            if (settings['account'],settings['marketplace'],settings['currency'])!=('AM01849','US','USD'):
                raise RuntimeError('Unexpected inferred context; confirm source account before importing.')
            check=client.post('/api/sales-analysis/imports/'+preview['id']+'/check',json=settings)
            check.raise_for_status()
            if check.json()['invalid']:raise RuntimeError(json.dumps(check.json()['errors'],ensure_ascii=True))
            result=client.post('/api/sales-analysis/imports/'+preview['id']+'/confirm',json=settings)
            result.raise_for_status()
            print(json.dumps({'filename':filename,'summary':result.json()['report']},ensure_ascii=True),flush=True)
    return app


if __name__=='__main__':
    uvicorn.run(make_sales_preview(),host='127.0.0.1',port=8013,access_log=False)
