"""Reattribute existing facts using relationship tables; retain metric data and audit history."""
import json
import os
import sys
from collections import Counter
from pathlib import Path
from dotenv import dotenv_values
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'backend'))
from app.database import make_engine,database_url
from app.sales_analysis import SalesReport,SalesFact,registry,match_fact,dumps,now,MATCHING_VERSION


def main():
    apply='--apply' in sys.argv
    config=os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV','')
    if not config or not Path(config).is_file():raise RuntimeError('Load deployment common.ps1 first.')
    if database_url()!=dotenv_values(config).get('DATABASE_URL'):raise RuntimeError('Deployment database target mismatch.')
    engine=make_engine(database_url());changes=Counter();failures=[];summary=[]
    with Session(engine) as session:
        index=registry(session)
        for b in session.scalars(select(SalesReport).where(SalesReport.status=='committed')):
            statuses=Counter();changed=0
            for row in session.scalars(select(SalesFact).where(SalesFact.import_id==b.id).with_for_update()):
                before=json.loads(row.attribution)
                try:
                    after=match_fact(json.loads(row.content),{'account':b.account,'marketplace':b.marketplace},index,
                                     before.get('selected_link',''),before.get('selected_product',''))
                except HTTPException:
                    failures.append({'batch':b.id,'row':row.row_number,'reason':'Previously selected relationship is no longer valid; retained for manual review.'})
                    statuses[before['status']]+=1;continue
                statuses[after['status']]+=1
                significant=('status','dimensions','ambiguous','evidence','package_skus','bundle_relations','candidate_links','candidate_products','matching_version')
                if all(before.get(k)==after.get(k) for k in significant):continue
                changed+=1
                old=before['dimensions'].get('sales','未匹配');new=after['dimensions'].get('sales','未匹配')
                if old!=new:changes[old+' → '+new]+=1
                if apply:
                    history=json.loads(row.audit);history.append({'actor':'registry-attribution-v3','at':now(),'action':'以 ASIN / online_sku 对应关系表为准，取消别名归属','before':before,'after':after})
                    row.attribution=dumps(after);row.audit=dumps(history);row.revision+=1
            summary.append({'filename':b.filename,'updated_rows':changed,'matches':dict(statuses)})
            if apply:
                report=json.loads(b.report);report.update({'matches':dict(statuses),'matching_version':MATCHING_VERSION,'attribution_policy':'relationship_table_only'})
                b.report=dumps(report)
        if apply:session.commit()
        print(json.dumps({'apply':apply,'reports':summary,'sales_changes':dict(changes),'manual_review':failures},ensure_ascii=True))
    engine.dispose()


if __name__=='__main__':main()
