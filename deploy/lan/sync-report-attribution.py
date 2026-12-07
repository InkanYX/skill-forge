"""Backfill existing imported facts using current registry; verify source integrity."""
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'backend'))
from dotenv import dotenv_values
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import database_url, make_engine
from app.sales_analysis import SalesFact, SalesReport
from app.sales_registry_sync import refresh_attribution, lock_attribution


def signature(session):
    result = hashlib.sha256()
    count = 0
    for model, fields in (
        (SalesReport, ('id','owner_id','author','shared','archived','status','family','file_hash','payload','metadata_json','account','marketplace','currency','start','end','created_at','committed_at')),
        (SalesFact, ('id','import_id','identity','start','end','row_number','content','metrics'))):
        for row in session.scalars(select(model).order_by(model.id)):
            result.update(json.dumps([getattr(row,k) for k in fields], ensure_ascii=True).encode())
            count += 1
    return result.hexdigest(), count


def main():
    path = os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV', '')
    if not path or database_url() != dotenv_values(path).get('DATABASE_URL'):
        raise RuntimeError('Deployment database target mismatch.')
    engine = make_engine(database_url())
    apply = '--apply' in sys.argv
    try:
        with Session(engine) as session:
            lock_attribution(session)
            before = signature(session)
            report = refresh_attribution(session, 'deployment-registry-sync', reason='补齐历史报表与最新对应关系同步')
            session.flush()
            if signature(session) != before:
                raise RuntimeError('Source data integrity mismatch; transaction will roll back.')
            if apply:
                session.commit()
            else:
                session.rollback()
            print(json.dumps({'apply': apply, **report, 'source_integrity': 'unchanged', 'source_rows_checked': before[1]}))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
