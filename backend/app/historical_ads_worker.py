"""Persistent serial import queue, bounded batches and recoverable interruptions."""
import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from app.historical_ads_models import HistoricalImport, HistoricalAdFact, HistoricalRelation
from app.historical_ads_parser import records,store_from_filename
from app.historical_ads_dedup import DedupAudit


def dumps(value): return json.dumps(value, ensure_ascii=False, default=str)
def now(): return datetime.now(timezone.utc).isoformat()
def source_path(directory, batch):
    return Path(directory) / 'historical-ads' / (batch.id + Path(batch.filename).suffix.lower())


def process_import(engine, directory, identifier, stop=None):
    stop = stop or threading.Event()
    with Session(engine) as session, session.begin():
        claimed = session.execute(update(HistoricalImport).where(
            HistoricalImport.id == identifier, HistoricalImport.status == 'queued').values(status='processing', updated_at=now()))
        if not claimed.rowcount: return
        batch = session.get(HistoricalImport, identifier)
        path = source_path(directory, batch); kind = batch.kind; settings = json.loads(batch.settings)
        if kind=='ads' and not settings.get('store'):
            settings['store']=store_from_filename(batch.filename)
            batch.settings=dumps(settings)
        owner = batch.owner_id
    model = HistoricalAdFact if kind == 'ads' else HistoricalRelation
    audit = None
    try:
        with open(path,'rb') as stream: digest = hashlib.file_digest(stream,'sha256').hexdigest()
        with Session(engine) as session, session.begin():
            previous = session.scalars(select(HistoricalImport).where(HistoricalImport.id != identifier,
                HistoricalImport.owner_id == owner, HistoricalImport.kind == kind,
                HistoricalImport.file_hash == digest,
                HistoricalImport.status.in_(['review','active','archived'])))
            prior=next((item for item in previous if all(json.loads(item.settings).get(k,default)==settings.get(k,default)
                        for k,default in [('sheet',''),('mapping',{}),('encoding','auto'),('store',''),('default_marketplace','')])),None)
            if prior:
                current = session.get(HistoricalImport, identifier)
                current.status='duplicate'; current.file_hash=digest
                current.error='文件与已导入批次完全相同，未重复计入：'+prior.filename
                return
            session.execute(delete(model).where(model.import_id==identifier))
            current = session.get(HistoricalImport, identifier)
            current.rows=0;current.rejected=0;current.file_hash=digest
        headers=[]
        if kind == 'ads': audit = DedupAudit(path.parent, stop)
        rows=bad=cross=0; errors=[]; pending=[]; scopes={}; currencies={};buffer_size=0
        def flush():
            with Session(engine) as session,session.begin():
                current=session.get(HistoricalImport,identifier)
                if stop.is_set() or current.status!='processing': raise InterruptedError()
                if pending: session.execute(model.__table__.insert(),pending)
                current.rows=rows;current.rejected=bad;current.updated_at=now()
            pending.clear()
        for line,value,error in records(path,settings,kind,lambda value:headers.extend(value),stop):
            if stop.is_set(): raise InterruptedError()
            if error:
                bad+=1
                if len(errors)<20:errors.append({'row':line,'message':error})
            else:
                if kind=='ads':
                    audit.add(line, value, headers, settings)
                    value['dedup_status']='included'
                    cross+=value['start'][:7]!=value['end'][:7]
                    key=(value['account'],value['marketplace'],value['currency'])
                    scope=scopes.setdefault(key,{'account':key[0],'marketplace':key[1],'currency':key[2],
                                                'start':value['start'],'end':value['end']})
                    if len(scopes)>5000: raise ValueError('账户及站点组合过多，请拆分导入。')
                    scope['start']=min(scope['start'],value['start']);scope['end']=max(scope['end'],value['end'])
                    currencies[value['currency']]=True
                value['details']=dumps(value['details'])
                buffer_size+=len(value['details'].encode('utf-8'))
                value['import_id']=identifier
                if kind=='ads': value['row_number']=line
                pending.append(value);rows+=1
            if (rows+bad)%1000==0 or buffer_size>=4*1024**2:
                flush();buffer_size=0
        flush()
        dedup = audit.finish(engine, identifier) if audit else None
        with Session(engine) as session,session.begin():
            current=session.get(HistoricalImport,identifier)
            if current.status!='processing':raise InterruptedError()
            current.summary=dumps({'errors':errors,'cross_month_rows':cross,'scopes':list(scopes.values()),
                'currencies':list(currencies),'headers':headers,'store':settings.get('store','') if kind=='ads' else '',
                'dedup':dedup})
            current.status='review' if rows else 'failed';current.updated_at=now()
            current.error='' if rows else '没有有效数据，请查看错误样例并修正字段或日期。'
    except InterruptedError:
        with Session(engine) as session,session.begin():
            current=session.get(HistoricalImport,identifier)
            if current.status=='processing':
                current.status='interrupted';current.error='处理已中断，原文件保留，可重新处理。'
    except Exception as exc:
        logging.getLogger(__name__).exception('Historical import failed: %s',identifier)
        with Session(engine) as session,session.begin():
            current=session.get(HistoricalImport,identifier)
            if current.status=='processing':
                current.status='failed'
                current.error=str(exc)[:500] if isinstance(exc,(ValueError,UnicodeError)) else '文件处理失败，请检查格式或磁盘空间后重试。'
                current.updated_at=now()
    finally:
        if audit: audit.close()


class HistoricalAdWorker:
    def __init__(self,engine,directory):
        self.engine=engine;self.directory=directory;self.stop_event=threading.Event()
        self.thread=threading.Thread(target=self.run,name='historical-ad-import',daemon=True)

    def start(self):
        # The deployed API is a single worker. Never publish partially written imports.
        with Session(self.engine) as session,session.begin():
            for batch in session.scalars(select(HistoricalImport).where(HistoricalImport.kind=='ads',HistoricalImport.status!='removed')):
                settings=json.loads(batch.settings)
                if not settings.get('store'):
                    settings['store']=store_from_filename(batch.filename)
                    batch.settings=dumps(settings)
                summary=json.loads(batch.summary)
                if not summary.get('store'):
                    summary['store']=settings['store']
                    batch.summary=dumps(summary)
            session.execute(update(HistoricalImport).where(HistoricalImport.status=='processing').values(
                status='interrupted',error='服务重启中断了处理，可从原文件重新处理。',updated_at=now()))
        self.thread.start()

    def stop(self):self.stop_event.set();self.thread.join(timeout=15)

    def run(self):
        while not self.stop_event.is_set():
            try:
                with Session(self.engine) as session:
                    identifier=session.scalar(select(HistoricalImport.id).where(HistoricalImport.status=='queued')
                        .order_by(HistoricalImport.created_at).limit(1))
                if identifier:process_import(self.engine,self.directory,identifier,self.stop_event)
                else:self.stop_event.wait(2)
            except Exception:
                logging.getLogger(__name__).exception('Historical import queue unavailable')
                self.stop_event.wait(5)
