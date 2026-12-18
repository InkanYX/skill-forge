"""Private watch management and explicitly selected read-only team monitoring."""
import hashlib
import io
import json
import re
import time
from datetime import datetime, timezone
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.competitor_monitor_models import MonitorTarget, MonitorReference, MonitorRun, MonitorEvent, MonitorAudit
from app.creation_materials import inspect_material, preview_bytes
from app.monitor_collector import product_url
from app.monitor_engine import audit, cents, display_price, enqueue, next_due, now
from app.monitor_images import features
from app.monitor_prices import PRICE_BASIS
from app.database import UserAccount


class TargetInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title: str=Field(min_length=1,max_length=120)
    url: str=Field(min_length=1,max_length=1600)
    sku: str=Field(default='',max_length=100)
    brand: str=Field(default='',max_length=120)
    variant: str=Field(default='',max_length=500)
    postal_code: str=Field(pattern=r'^[0-9]{5}$')
    seller_id: str=Field(default='',max_length=100)
    required_price: str|None=None
    tolerance_cents: int=Field(default=0,ge=0,le=10000000)
    daily_time: str=Field(default='09:30',pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')
    notes: str=Field(default='',max_length=5000)
    enabled: bool=False
    revision: int=Field(default=0,ge=0)
    monitor_rating: bool=False
    rating_threshold: int=Field(default=10,ge=1,le=500)
    monitor_variations: bool=False
    expected_children: list[str]=Field(default_factory=list,max_length=20)
    expected_parent: str=Field(default='',max_length=10)

    @field_validator('expected_children')
    @classmethod
    def children_valid(cls,values):
        result=list(dict.fromkeys(v.strip().upper() for v in values))
        if any(not re.fullmatch(r'[A-Z0-9]{10}',v) for v in result): raise ValueError('子 ASIN 必须是10位字母或数字。')
        return result

    @field_validator('expected_parent')
    @classmethod
    def parent_valid(cls,value):
        value=value.strip().upper()
        if value and not re.fullmatch(r'[A-Z0-9]{10}',value): raise ValueError('父 ASIN 格式不正确。')
        return value

    @field_validator('title','sku','brand','variant','seller_id','notes')
    @classmethod
    def trimmed(cls,value): return value.strip()

    @field_validator('url')
    @classmethod
    def url_valid(cls,value): return product_url(value)[2]

    @field_validator('required_price')
    @classmethod
    def price_valid(cls,value):
        if not value or not value.strip(): return None
        amount=cents(value)
        return f'{amount//100}.{amount%100:02d}'

    @model_validator(mode='after')
    def name_valid(self):
        if not self.title: raise ValueError('请填写监控名称。')
        if self.monitor_variations and (product_url(self.url)[0]!='amazon' or len(self.expected_children)<2):
            raise ValueError('变体监控仅支持 Amazon，请至少确认两个应在同一组的子 ASIN。')
        return self


class RunInput(BaseModel):
    request_id: UUID


class VerificationInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    challenge_id: UUID
    action: Literal['continue','cancel']


class EventInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    handling: Literal['open','in_progress','resolved','ignored']
    review: Literal['pending','confirmed_reuse','false_positive','authorized_use','needs_more_evidence']='pending'
    notes: str=Field(default='',max_length=4000)
    unread: bool=False


def _file_url(target_id,key,scope='mine'):
    return '/api/competitor-monitor/targets/'+target_id+'/evidence?'+urlencode({'key':key,'scope':scope})


def run_view(row,scope='mine'):
    observation=json.loads(row.observation);result=json.loads(row.result)
    # Preserve a useful page reading without treating an unverified location as
    # a comparable price. This also works for existing historical observations.
    if 'price' in result and not result['price'].get('basis') and result['price'].get('observed_cents') is None and observation.get('currency')=='USD':
        try: captured=display_price(observation.get('raw_price',''))
        except ValueError: captured=None
        if captured is not None: result['price']['captured_cents']=captured
    for item in observation.get('images',[]): item['preview_url']=_file_url(row.target_id,item['file'],scope)
    if observation.get('screenshot'): observation['screenshot_url']=_file_url(row.target_id,observation['screenshot'],scope)
    for item in result.get('images',{}).get('changes',[]):
        for key in ('current','previous'):
            if item.get(key): item[key+'_url']=_file_url(row.target_id,item[key],scope)
    for item in result.get('reuse',{}).get('findings',[]):
        item['image_url']=_file_url(row.target_id,item['image'],scope);item['reference_url']=_file_url(row.target_id,item['reference_file'],scope)
    return {'id':row.id,'target_id':row.target_id,'trigger':row.trigger,'business_date':row.business_date,
        'missed_dates':json.loads(row.missed_dates),'snapshot':json.loads(row.snapshot),'status':row.status,
        'observation':observation,'result':result,'attempts':json.loads(row.attempts),'error':row.error,
        'created_at':row.created_at,'updated_at':row.updated_at}


def event_view(row):
    return {key:getattr(row,key) for key in ('id','target_id','kind','summary','first_run_id','last_run_id','first_seen','last_seen','unread','handling','review','notes')}


def settings_of(value):
    return value.model_dump(exclude={'title','url','enabled','revision'})


def monitor_read(query,scope):
    return query.execution_options(monitor_team_read=True) if scope=='team' else query


def schedule_readiness(session,target,settings=None,scope='mine'):
    settings=json.loads(target.settings) if settings is None else settings
    reason=None
    query=select(MonitorRun).where(MonitorRun.target_id==target.id,
        MonitorRun.status.in_(('succeeded','partial'))).order_by(MonitorRun.created_at.desc())
    for row in session.scalars(monitor_read(query,scope)):
        snap=json.loads(row.snapshot)
        keys=['variant','seller_id']+(['postal_code'] if target.platform=='amazon' else [])
        if settings.get('monitor_variations'): keys+=['expected_children','expected_parent']
        if snap.get('url')!=target.url or any(snap.get(k)!=settings.get(k) for k in keys):
            reason=reason or '链接、规格、卖家、配送邮编或变体基准已变更，请按当前配置重新检查。'
            continue
        observation=json.loads(row.observation);result=json.loads(row.result)
        if not observation.get('identity_verified'):
            reason=reason or '本次商品或所选规格未验证，请核对规格设置后重新检查。'
            continue
        price=result.get('price',{});images=result.get('images',{})
        checks=[('含运费价格',price.get('basis')==PRICE_BASIS and price.get('observed_cents') is not None,
                 price.get('reason') or '价格或配送上下文尚未验证'),
                ('商品图片',bool(observation.get('gallery_complete')) and images.get('status') in ('baseline','changed','unchanged'),
                 images.get('reason') or '完整画廊尚未采集')]
        if settings.get('monitor_rating'):
            rating=result.get('rating',{})
            checks.append(('评分',bool(snap.get('monitor_rating')) and rating.get('status') in ('baseline','changed','unchanged'),
                           rating.get('reason') or '评分及数量尚未验证'))
        if settings.get('monitor_variations'):
            variations=result.get('variations',{})
            checks.append(('变体',bool(snap.get('monitor_variations')) and variations.get('coverage')=='complete' and variations.get('status') in ('intact','split','suspected_split','parent_changed'),
                           variations.get('reason') or '变体选项尚未完整验证'))
        available=[name for name,valid,_ in checks if valid]
        warnings=[name+'：'+detail for name,valid,detail in checks if not valid]
        if available:
            return {'allowed':True,'reason':'可开启定时；已验证：'+'、'.join(available)+'。',
                    'warnings':warnings,'verified':available,'run_id':row.id}
        reason=reason or '已完成采集但尚无可验证的监控项。'+'；'.join(warnings)
    return {'allowed':False,'reason':reason or '尚未完成试运行，请先保存并立即检查。','warnings':[],'verified':[],'run_id':None}


def can_schedule(session,target,settings=None,scope='mine'):
    return schedule_readiness(session,target,settings,scope)['allowed']


def target_view(session,row,detail=False,viewer=None,scope='mine'):
    owner=session.get(UserAccount,row.owner_id) if row.owner_id else None
    latest=session.scalar(monitor_read(select(MonitorRun).where(MonitorRun.target_id==row.id).order_by(MonitorRun.created_at.desc()).limit(1),scope))
    latest_success=session.scalar(monitor_read(select(MonitorRun).where(MonitorRun.target_id==row.id,MonitorRun.status=='succeeded').order_by(MonitorRun.created_at.desc()).limit(1),scope))
    events=list(session.scalars(monitor_read(select(MonitorEvent).where(MonitorEvent.target_id==row.id).order_by(MonitorEvent.last_seen.desc()),scope)))
    readiness=schedule_readiness(session,row,scope=scope)
    value={'id':row.id,'title':row.title,'url':row.url,'platform':row.platform,'item_id':row.item_id,
        'owner':{'id':row.owner_id,'username':owner.username if owner else '', 'name':(owner.display_name or owner.username) if owner else '未分配账号'},
        'can_manage':row.owner_id==viewer,
        'settings':json.loads(row.settings),'revision':row.revision,'enabled':row.enabled,'next_due':datetime.fromtimestamp(row.next_due,timezone.utc).isoformat() if row.enabled else None,
        'can_schedule':readiness['allowed'],'schedule_readiness':readiness,'latest':run_view(latest,scope) if latest else None,
        'last_success_at':latest_success.updated_at if latest_success else None,
        'unread':sum(e.unread for e in events),'open_events':sum(e.handling in ('open','in_progress') for e in events),
        'created_at':row.created_at,'updated_at':row.updated_at}
    if detail:
        from app.monitor_related import source_profile, public_profile
        value['product_profile'] = public_profile(source_profile(session, row, scope), scope)
        value['runs']=[run_view(r,scope) for r in session.scalars(monitor_read(select(MonitorRun).where(MonitorRun.target_id==row.id).order_by(MonitorRun.created_at.desc()).limit(100),scope))]
        value['events']=[event_view(e) for e in events]
        value['references']=[{'id':r.id,'name':r.name,'size':r.size,'digest':r.digest,'preview_url':_file_url(row.id,'references/'+r.id,scope)} for r in session.scalars(monitor_read(select(MonitorReference).where(MonitorReference.target_id==row.id,MonitorReference.archived.is_(False)),scope))]
        if row.owner_id==viewer:
            value['audits']=[{'action':r.action,'detail':json.loads(r.detail),'created_at':r.created_at} for r in session.scalars(select(MonitorAudit).where(MonitorAudit.target_id==row.id).order_by(MonitorAudit.created_at.desc()).limit(100))]
    return value


def build_monitor_router(engine,directory):
    router=APIRouter(prefix='/api/competitor-monitor',tags=['competitor-monitor'])

    def load(session,identifier,owner,scope='mine'):
        row=session.scalar(monitor_read(select(MonitorTarget).where(MonitorTarget.id==str(identifier)),scope))
        if not row or (scope!='team' and row.owner_id!=owner) or row.archived: raise HTTPException(404,'监控项目不存在。')
        return row

    def require_db():
        if engine is None: raise HTTPException(503,'请先配置数据库。')

    @router.get('/record-owners')
    def owners():
        from app.research_records import record_owners
        require_db()
        with Session(engine) as session:
            return record_owners(session, monitor_read(select(MonitorTarget.owner_id).where(MonitorTarget.archived.is_(False)), 'team'))

    @router.get('/targets')
    def targets(request:Request,scope:Literal['mine','team']='mine',owner_id:str=''):
        require_db()
        with Session(engine) as session:
            query=select(MonitorTarget).where(MonitorTarget.archived.is_(False))
            if scope=='mine': query=query.where(MonitorTarget.owner_id==request.state.image_owner)
            elif owner_id: query=query.where(MonitorTarget.owner_id==owner_id)
            return [target_view(session,row,viewer=request.state.image_owner,scope=scope) for row in session.scalars(monitor_read(query.order_by(MonitorTarget.created_at.desc()),scope))]

    @router.post('/targets',status_code=201)
    def create(body:TargetInput,request:Request):
        require_db()
        if body.enabled: raise HTTPException(422,'先保存并完成一次有效试运行，再启用每日自动监控。')
        platform,item_id,url=product_url(body.url)
        with Session(engine) as session,session.begin():
            row=MonitorTarget(id=str(uuid4()),owner_id=request.state.image_owner,title=body.title,platform=platform,item_id=item_id,url=url,
                settings=json.dumps(settings_of(body),ensure_ascii=False),enabled=False,archived=False,revision=1,
                next_due=next_due(body.daily_time),created_at=now(),updated_at=now())
            session.add(row);session.flush();audit(session,row,'created',settings_of(body))
            return target_view(session,row,True,viewer=request.state.image_owner)

    @router.get('/targets/{identifier}')
    def detail(identifier:UUID,request:Request,scope:Literal['mine','team']='mine'):
        require_db()
        with Session(engine) as session: return target_view(session,load(session,identifier,request.state.image_owner,scope),True,viewer=request.state.image_owner,scope=scope)

    @router.put('/targets/{identifier}')
    def edit(identifier:UUID,body:TargetInput,request:Request):
        require_db()
        with Session(engine) as session,session.begin():
            row=load(session,identifier,request.state.image_owner)
            if row.revision!=body.revision: raise HTTPException(409,'配置已更新，请刷新后重新保存。')
            platform,item_id,url=product_url(body.url)
            old=json.loads(row.settings)
            row.title,row.platform,row.item_id,row.url=body.title,platform,item_id,url
            settings=settings_of(body)
            readiness=schedule_readiness(session,row,settings)
            if body.enabled and not readiness['allowed']:
                raise HTTPException(409,readiness['reason'])
            if old.get('daily_time')!=body.daily_time or row.enabled!=body.enabled:
                row.next_due=next_due(body.daily_time)
            row.settings=json.dumps(settings,ensure_ascii=False);row.enabled=body.enabled;row.revision+=1;row.updated_at=now()
            audit(session,row,'updated',{'before':old,'after':settings,'enabled':row.enabled})
            session.flush();return target_view(session,row,True,viewer=request.state.image_owner)

    @router.delete('/targets/{identifier}')
    def archive(identifier:UUID,request:Request):
        require_db()
        with Session(engine) as session,session.begin():
            row=load(session,identifier,request.state.image_owner)
            if session.scalar(select(MonitorRun.id).where(MonitorRun.active_key==row.id)):
                raise HTTPException(409,'检查仍在进行，请结束后再归档。')
            row.enabled=False;row.archived=True;audit(session,row,'archived',{})
        return {'archived':True}

    @router.post('/targets/{identifier}/runs',status_code=202)
    def run(identifier:UUID,body:RunInput,request:Request):
        require_db()
        try:
            with Session(engine) as session,session.begin():
                row=load(session,identifier,request.state.image_owner)
                return run_view(enqueue(session,row,'manual:'+str(body.request_id)))
        except ValueError as error: raise HTTPException(409,str(error)) from None
        except IntegrityError:
            with Session(engine) as session:
                row=load(session,identifier,request.state.image_owner)
                active=session.scalar(select(MonitorRun).where(MonitorRun.active_key==row.id))
                if active: return run_view(active)
            raise HTTPException(409,'提交已处理，请刷新检查历史。') from None

    @router.post('/runs/{identifier}/verification')
    def verification(identifier:UUID,body:VerificationInput,request:Request):
        require_db()
        with Session(engine) as session,session.begin():
            run=session.scalar(select(MonitorRun).where(MonitorRun.id==str(identifier)).with_for_update())
            if not run or run.owner_id!=request.state.image_owner: raise HTTPException(404,'检查任务不存在。')
            target=load(session,run.target_id,request.state.image_owner)
            data=json.loads(run.observation);state=data.get('verification',{})
            if run.status!='waiting_for_verification' or state.get('challenge_id')!=str(body.challenge_id):
                raise HTTPException(409,'当前人工验证已结束或已更新，请刷新页面。')
            if not run.lease_until or run.lease_until<=time.time() or datetime.fromisoformat(state['expires_at']).timestamp()<=time.time():
                raise HTTPException(409,'人工验证已超时，请刷新后重新检查。')
            if state.get('action') not in ('wait',body.action):
                raise HTTPException(409,'已提交其他验证操作，请等待后台处理。')
            if state.get('action')==body.action: return run_view(run)
            old=run.observation
            state.update(action=body.action,state='continue_requested' if body.action=='continue' else 'cancel_requested',requested_at=now())
            data['verification']=state
            changed=session.execute(update(MonitorRun).where(MonitorRun.id==run.id,MonitorRun.status=='waiting_for_verification',MonitorRun.observation==old).values(observation=json.dumps(data,ensure_ascii=False),updated_at=now()))
            if changed.rowcount!=1: raise HTTPException(409,'验证状态已更新，请刷新页面。')
            audit(session,target,'verification_action',{'run_id':run.id,'challenge_id':str(body.challenge_id),'action':body.action})
            session.refresh(run);return run_view(run)

    @router.post('/targets/{identifier}/references',status_code=201)
    def upload(identifier:UUID,request:Request,file:Annotated[UploadFile,File()]):
        require_db()
        raw,mime,_=inspect_material(file.file.read(20*1024*1024+1),file.filename or '')
        if not mime.startswith('image/'): raise HTTPException(422,'原图仅接受 PNG、JPEG 或 WebP。')
        try: features(raw)
        except Exception: raise HTTPException(422,'图片无法解码或特征计算失败。') from None
        path=None
        try:
            with Session(engine) as session,session.begin():
                row=load(session,identifier,request.state.image_owner)
                # Serialize gallery edits and enforce limits under concurrent uploads.
                session.scalar(select(MonitorTarget).where(MonitorTarget.id==row.id).with_for_update())
                refs=list(session.scalars(select(MonitorReference).where(MonitorReference.target_id==row.id,MonitorReference.archived.is_(False))))
                if len(refs)>=100 or sum(r.size for r in refs)+len(raw)>300*1024*1024:
                    raise HTTPException(422,'原图库上限为100张、合计300MB。')
                digest=hashlib.sha256(raw).hexdigest()
                if any(r.digest==digest for r in refs): raise HTTPException(409,'这张原图已在当前监控图库中。')
                ref=MonitorReference(id=str(uuid4()),owner_id=row.owner_id,target_id=row.id,name=(file.filename or '原图')[:200],digest=digest,media_type=mime,size=len(raw),archived=False,created_at=now())
                path=directory/'competitor-monitor'/row.id/'references'/ref.id
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                session.add(ref);row.revision+=1;row.updated_at=now();audit(session,row,'reference_added',{'id':ref.id,'name':ref.name,'digest':digest})
                session.flush();result=target_view(session,row,True,viewer=request.state.image_owner)
            return result
        except Exception:
            if path is not None: path.unlink(missing_ok=True)
            raise

    @router.delete('/targets/{identifier}/references/{reference_id}')
    def archive_ref(identifier:UUID,reference_id:UUID,request:Request):
        require_db()
        with Session(engine) as session,session.begin():
            row=load(session,identifier,request.state.image_owner);ref=session.get(MonitorReference,str(reference_id))
            if not ref or ref.target_id!=row.id: raise HTTPException(404,'原图不存在。')
            ref.archived=True;row.revision+=1;audit(session,row,'reference_archived',{'id':ref.id})
            session.flush();return target_view(session,row,True,viewer=request.state.image_owner)

    @router.patch('/events/{identifier}')
    def review(identifier:UUID,body:EventInput,request:Request):
        require_db()
        with Session(engine) as session,session.begin():
            event=session.get(MonitorEvent,str(identifier))
            if not event or event.owner_id!=request.state.image_owner: raise HTTPException(404,'事件不存在。')
            row=load(session,event.target_id,request.state.image_owner)
            for key,value in body.model_dump().items(): setattr(event,key,value)
            history=json.loads(event.history);history.append({'at':now(),'action':'reviewed','actor':request.state.image_owner,**body.model_dump()})
            event.history=json.dumps(history,ensure_ascii=False);audit(session,row,'event_review',{'event_id':event.id,**body.model_dump()})
            session.flush();return target_view(session,row,True,viewer=request.state.image_owner)

    @router.get('/targets/{identifier}/evidence')
    def evidence(identifier:UUID,key:str,request:Request,scope:Literal['mine','team']='mine'):
        require_db()
        with Session(engine) as session: row=load(session,identifier,request.state.image_owner,scope)
        if not re.fullmatch(r'(?:references/[0-9a-f-]{36}|runs/[0-9a-f-]{36}/(?:image-\d{3}\.bin|page\.jpg))',key):
            raise HTTPException(422,'证据编号无效。')
        path=directory/'competitor-monitor'/row.id/key
        if not path.is_file(): raise HTTPException(410,'证据缺失或已过期，历史记录仍保留。')
        return Response(preview_bytes(path,False),media_type='image/jpeg',headers={'Cache-Control':'private, max-age=300','X-Content-Type-Options':'nosniff'})

    @router.get('/targets/{identifier}/export')
    def export(identifier:UUID,request:Request,start:str='',end:str='',status:str='',scope:Literal['mine','team']='mine'):
        require_db()
        if start and end and start>end: raise HTTPException(422,'开始日期不能晚于结束日期。')
        if status and status not in ('queued','running','waiting_for_verification','succeeded','partial','failed'): raise HTTPException(422,'检查状态无效。')
        for value in (start,end):
            if value:
                try: datetime.strptime(value,'%Y-%m-%d')
                except ValueError: raise HTTPException(422,'日期格式需为 YYYY-MM-DD。') from None
        from openpyxl import Workbook
        with Session(engine) as session:
            row=load(session,identifier,request.state.image_owner,scope)
            query=select(MonitorRun).where(MonitorRun.target_id==row.id)
            if start: query=query.where(MonitorRun.business_date>=start)
            if end: query=query.where(MonitorRun.business_date<=end)
            if status: query=query.where(MonitorRun.status==status)
            runs=session.scalars(monitor_read(query.order_by(MonitorRun.created_at),scope)).all()
            workbook=Workbook();sheet=workbook.active;sheet.title='检查明细'
            matches=workbook.create_sheet('图片命中');scope_sheet=workbook.create_sheet('任务与口径')
            signals_sheet=workbook.create_sheet('评分与变体')
            signals_sheet.append(['检查编号','业务日期','实际时间','评分','精确数量','上次评分','变化星数','评分状态','对比范围','变体状态','子ASIN到父ASIN','变体说明','数量口径','页面数量原文','数量读取说明','逐子体证据与原因','变体检查方式','页面尺寸选项','尺寸选项缺失ASIN','配送地址核实'])
            sheet.append(['检查编号','业务日期','实际时间','平台','商品ID','内部SKU','链接','卖家','邮编','指定含运费总价USD','核实总价USD','价差USD','历史变动USD','价格结果','图片结果','覆盖','状态','错误','商品价USD','运费USD','读取总价USD','价格口径'])
            matches.append(['检查编号','原图ID','原图文件名','匹配类型','页面图片证据','原图证据','pHash距离','人工复核说明'])
            def text(value):
                value=str(value or '')
                return "'"+value if value.startswith(('=','+','-','@','\t','\r')) else value
            for run in runs:
                snap=json.loads(run.snapshot);obs=json.loads(run.observation);res=json.loads(run.result);price=res.get('price',{})
                money=lambda key:price[key]/100 if price.get(key) is not None else None
                rating=res.get('rating',{});variations=res.get('variations',{})
                stars=lambda key:rating[key]/100 if rating.get(key) is not None else None
                signals_sheet.append([run.id,run.business_date,obs.get('observed_at',''),stars('value'),rating.get('count'),stars('previous_value'),stars('delta'),rating.get('status','disabled'),text(rating.get('scope','')),variations.get('status','disabled'),text(json.dumps(variations.get('parents',{}),ensure_ascii=False)),text(variations.get('reason','')),text(rating.get('count_kind','rating')),text(rating.get('count_text','')),text(rating.get('count_reason','')),text(json.dumps(variations.get('details',{}),ensure_ascii=False)),text(variations.get('method','parent-asins-legacy')),text(json.dumps(variations.get('options',[]),ensure_ascii=False)),text(','.join(variations.get('missing',[]))),text(json.dumps(obs.get('delivery_context',{}),ensure_ascii=False))])
                sheet.append([text(run.id),run.business_date,obs.get('observed_at',''),snap['platform'],text(snap['item_id']),text(snap.get('sku','')),snap['url'],text(obs.get('seller','')),snap['postal_code'],money('required_cents'),money('observed_cents'),money('difference_cents'),money('change_cents'),price.get('status','unverified'),res.get('images',{}).get('status','unverified'),res.get('coverage','failed'),run.status,text(run.error or price.get('reason','')),money('item_cents'),money('shipping_cents'),money('total_cents'),price.get('basis','item-only-legacy')])
                for finding in res.get('reuse',{}).get('findings',[]):
                    matches.append([run.id,finding['reference_id'],text(finding['reference_name']),finding['match_type'],_file_url(row.id,finding['image'],scope),_file_url(row.id,finding['reference_file'],scope),finding['phash_distance'],'见网站事件复核记录；检测结果不自动认定侵权。'])
            scope_sheet.append(['导出时间UTC',now()]);scope_sheet.append(['筛选',json.dumps({'start':start,'end':end,'status':status},ensure_ascii=False)])
            scope_sheet.append(['范围','美国站；固定邮编；当前展示报价；图片限商品主图与轮播。'])
            scope_sheet.append(['口径','新检查使用USD商品单件价加运费核对指定总价，不含税费和需领取优惠券；未知运费不当作免费。旧记录保留原口径，不与新总价混比；图片证据链接需登录本网站访问。'])
            scope_sheet.append(['历史','每次配置、原图版本和实际采集结果均冻结保存；失败不代表恢复正常。'])
            scope_sheet.append(['事件复核导出快照','事件ID','处理状态','复核结论','备注','最后发现UTC'])
            for event in session.scalars(monitor_read(select(MonitorEvent).where(MonitorEvent.target_id==row.id).order_by(MonitorEvent.last_seen),scope)):
                scope_sheet.append(['事件',event.id,event.handling,event.review,text(event.notes),event.last_seen])
            for ws in workbook:
                ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
                for col in ws.columns:
                    ws.column_dimensions[col[0].column_letter].width=22
            for cells in sheet.iter_rows(min_row=2,min_col=10,max_col=13):
                for cell in cells: cell.number_format='0.00'
            buffer=io.BytesIO();workbook.save(buffer)
        return Response(buffer.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="competitor-monitor.xlsx"'})

    return router
