"""Refresh package-only ambiguity; preserve facts, manual choices and unrelated attribution."""
import json
import sys
from collections import Counter
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.orm import Session

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'backend'))
from app.database import make_engine,database_url
from app.sales_analysis import SalesReport,SalesFact,registry,match_fact,dumps,now


def main():
    apply='--apply' in sys.argv
    engine=make_engine(database_url())
    with Session(engine) as session:
        index=registry(session);updated=0;reports=set()
        batches={b.id:b for b in session.scalars(select(SalesReport).where(SalesReport.status=='committed'))}
        for row in session.scalars(select(SalesFact).where(SalesFact.import_id.in_(batches)).with_for_update()):
            before=json.loads(row.attribution)
            if set(before.get('ambiguous',{}))!={'sku'} or before.get('selected_link') or before.get('selected_product'):continue
            b=batches[row.import_id]
            after=match_fact(json.loads(row.content),{'account':b.account,'marketplace':b.marketplace},index)
            # Only normalize known package components; all previously confirmed dimensions must agree.
            if not after.get('package_skus') or after['status']!='matched':continue
            if any(after['dimensions'].get(k)!=v for k,v in before['dimensions'].items()):continue
            updated+=1;reports.add(b.id)
            if apply:
                history=json.loads(row.audit);history.append({'actor':'package-normalization','action':'按用户确认的多包裹规则修正','at':now(),'before':before,'after':after})
                row.attribution=dumps(after);row.audit=dumps(history);row.revision+=1
        if apply:
            session.flush()
            for identifier in reports:
                b=batches[identifier];summary=json.loads(b.report)
                summary['matches']=dict(Counter(json.loads(a)['status'] for a in session.scalars(select(SalesFact.attribution).where(SalesFact.import_id==identifier))))
                b.report=dumps(summary)
            session.commit()
        print(json.dumps({'apply':apply,'package_rows_normalized':updated,'reports':len(reports)}))
    engine.dispose()


if __name__=='__main__':main()
