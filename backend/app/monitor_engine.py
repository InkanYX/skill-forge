"""Persistent daily scheduling, bounded retries and independent monitor verdicts."""
import hashlib
import inspect
import json
import re
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.competitor_monitor_models import MonitorTarget, MonitorReference, MonitorRun, MonitorEvent, MonitorAudit
from app.database import UserAccount
from app.monitor_collector import collect, CollectionError
from app.monitor_images import ALGORITHM, compare_gallery, compare_references, features
from app.monitor_prices import PRICE_BASIS
from app.monitor_sessions import acquire_browser_session

LOCAL = timezone(timedelta(hours=8))


def now():
    return datetime.now(timezone.utc).isoformat()


def cents(value):
    try:
        if isinstance(value,bool): raise ValueError()
        number=Decimal(str(value))
        if not number.is_finite() or number <= 0 or number*100 != (number*100).to_integral_value(): raise ValueError()
        if number > Decimal('100000000'): raise ValueError()
        return int(number*100)
    except (ValueError,InvalidOperation,TypeError):
        raise ValueError('价格需为大于0、精确到美分的有效数字。') from None


def display_price(raw):
    # Refuse ranges, multiple prices, coupons, non-US separators and stray digits.
    match=re.fullmatch(r'\s*(?:Now\s*)?(?:US\s*)?\$?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,3})?)\s*',raw or '',re.I)
    return cents(match[1].replace(',','')) if match else None


def due_at(day, daily_time):
    hour,minute=map(int,daily_time.split(':'))
    return datetime.combine(day,datetime.min.time(),LOCAL).replace(hour=hour,minute=minute).timestamp()


def next_due(daily_time, timestamp=None):
    timestamp=time.time() if timestamp is None else timestamp
    today=datetime.fromtimestamp(timestamp,LOCAL).date()
    value=due_at(today,daily_time)
    return value if value>timestamp else due_at(today+timedelta(days=1),daily_time)


def audit(session,target,action,detail):
    session.add(MonitorAudit(id=str(uuid4()),owner_id=target.owner_id,target_id=target.id,
        action=action,detail=json.dumps(detail,ensure_ascii=False),created_at=now()))


def enqueue(session, target, key, trigger='manual', business_date=None, missed=None):
    duplicate=session.scalar(select(MonitorRun).where(MonitorRun.request_key==key))
    if duplicate:
        if duplicate.target_id != target.id: raise ValueError('该提交标识已用于其他商品。')
        return duplicate
    active=session.scalar(select(MonitorRun).where(MonitorRun.active_key==target.id))
    if active: return active
    settings=json.loads(target.settings)
    refs=list(session.scalars(select(MonitorReference).where(MonitorReference.target_id==target.id,MonitorReference.archived.is_(False))))
    snapshot={**settings,'platform':target.platform,'item_id':target.item_id,'url':target.url,'price_basis':PRICE_BASIS,
        'revision':target.revision,'references':[{'id':r.id,'name':r.name,'digest':r.digest,'file':'references/'+r.id} for r in refs],
        'algorithm':ALGORITHM,'title':target.title,'target_id':target.id}
    row=MonitorRun(id=str(uuid4()),owner_id=target.owner_id,target_id=target.id,request_key=key,
        active_key=target.id,trigger=trigger,business_date=business_date or datetime.now(LOCAL).date().isoformat(),
        missed_dates=json.dumps(missed or []),snapshot=json.dumps(snapshot,ensure_ascii=False),status='queued',
        observation='{}',result='{}',attempts='[]',error='',next_attempt=0,created_at=now(),updated_at=now())
    session.add(row);session.flush()
    return row


def schedule_due(engine, timestamp=None):
    timestamp=time.time() if timestamp is None else timestamp
    today=datetime.fromtimestamp(timestamp,LOCAL).date()
    total=0
    with Session(engine) as session,session.begin():
        targets=session.scalars(select(MonitorTarget).where(MonitorTarget.enabled.is_(True),MonitorTarget.archived.is_(False),
            MonitorTarget.next_due<=timestamp).with_for_update(skip_locked=True)).all()
        for target in targets:
            account=session.get(UserAccount,target.owner_id)
            if account is not None and not account.is_active: continue
            if session.scalar(select(MonitorRun.id).where(MonitorRun.active_key==target.id)): continue
            settings=json.loads(target.settings)
            latest=today if due_at(today,settings['daily_time'])<=timestamp else today-timedelta(days=1)
            first=datetime.fromtimestamp(target.next_due,LOCAL).date()
            if latest<first: continue
            missed=[]
            date=first
            # Keep all missed business dates, bounded at ten years of downtime.
            while date<latest and len(missed)<3660:
                missed.append(date.isoformat());date+=timedelta(days=1)
            try:
                with session.begin_nested():
                    enqueue(session,target,f'schedule:{target.id}:{latest.isoformat()}', 'scheduled',latest.isoformat(),missed)
                    target.next_due=next_due(settings['daily_time'],timestamp)
                    total+=1
            except IntegrityError:
                pass
    return total


def evaluate(snapshot, observation, previous_price=None, previous_images=None, read=None):
    context=observation.get('identity_verified') and observation.get('context_verified')
    price={'status':'unverified','basis':PRICE_BASIS,'observed_cents':None,'required_cents':None,'difference_cents':None,
        'change_cents':None,'change_status':'unverified','reason':''}
    try: item=display_price(observation.get('raw_price',''))
    except ValueError: item=None
    fee=observation.get('shipping_fee') or {}
    shipping=fee.get('cents')
    if type(shipping) is not int or shipping<0 or fee.get('status') not in ('free','paid'):
        shipping=None
    if observation.get('currency')!='USD': item=None;shipping=None
    observed=item+shipping if item is not None and shipping is not None else None
    price.update(item_cents=item,shipping_cents=shipping,shipping_status=fee.get('status','unknown'),
                 captured_cents=observed,total_cents=observed)
    if snapshot.get('required_price'): price['required_cents']=cents(snapshot['required_price'])
    eligible=observation.get('identity_verified') and observed is not None and not observation.get('price_error') and not observation.get('unavailable')
    if context and eligible:
        price.update(status='observed',observed_cents=observed,change_status='baseline')
        if snapshot.get('required_price'):
            required=cents(snapshot['required_price']);delta=observed-required
            price.update(required_cents=required,difference_cents=delta,status='match' if delta==0 else 'within_tolerance' if abs(delta)<=snapshot.get('tolerance_cents',0) else 'below_required' if delta<0 else 'above_required')
        if previous_price and previous_price['result']['price'].get('basis')==PRICE_BASIS:
            old=previous_price['result']['price']['observed_cents']
            price.update(change_cents=observed-old,change_status='changed' if observed!=old else 'unchanged',
                previous_run_id=previous_price['id'],previous_cents=old)
    else:
        price['reason']=observation.get('price_error') or ('运费未能确认，暂时无法核对含运费总价。' if shipping is None else '价格、卖家、商品规格、配送邮编或币种尚未验证。')
        if eligible and price['required_cents'] is not None:
            delta=observed-price['required_cents']
            if abs(delta)>snapshot.get('tolerance_cents',0):
                price.update(provisional_difference_cents=delta,warning='疑似价格异常：当前商品价加运费偏离指定价；配送上下文待核实。')
    image_result={'status':'unverified','reason':'尚未完整采集商品画廊。'}
    image_identity=observation.get('identity_verified')
    if image_identity and observation.get('gallery_complete'):
        try:
            image_result=compare_gallery(observation,previous_images['observation']) if previous_images else {'status':'baseline','reason':'首次完整检查，已建立图片基准。'}
        except Exception:
            image_result={'status':'unverified','reason':'图片对比未完成，价格结果单独保留。'}
        if previous_images: image_result['previous_run_id']=previous_images['id']
    refs=[]
    missing=[]
    reference_deadline=time.monotonic()+45
    for ref in snapshot.get('references',[]):
        try:
            if time.monotonic()>reference_deadline: raise ValueError('原图库处理时间预算已用尽。')
            raw=read(ref['file'])
            if hashlib.sha256(raw).hexdigest()!=ref['digest']: raise ValueError()
            refs.append({**ref,'features':features(raw)})
        except Exception: missing.append(ref['id'])
    try:
        reuse=compare_references(observation.get('images',[]) if image_identity else [],refs,read) if refs and image_identity else {'status':'unconfigured' if not snapshot.get('references') else 'unverified','coverage':'unconfigured' if not snapshot.get('references') else 'failed','findings':[]}
    except Exception:
        reuse={'status':'unverified','coverage':'partial','findings':[],'reason':'原图匹配未完成，价格与画廊结果单独保留。'}
    if refs and (not observation.get('gallery_complete') or missing):
        reuse['coverage']='partial'
        if reuse['status']=='no_match_found': reuse['status']='unverified'
    reuse['missing_references']=missing
    return {'price':price,'images':image_result,'reuse':reuse,'algorithm':ALGORITHM,
        'coverage':'complete' if price['observed_cents'] is not None and observation.get('gallery_complete') and image_result['status']!='unverified' and not missing and reuse.get('coverage')!='partial' else 'partial'}


def record_events(session,target,run,result):
    findings=[];price=result.get('price',{})
    snapshot=json.loads(run.snapshot)
    seller=json.loads(run.observation).get('seller_id','')
    if price.get('change_status')=='changed':
        findings.append(('price_change',f'{seller}:{PRICE_BASIS}:{run.id}:{price["previous_cents"]}:{price["observed_cents"]}',f'含运费总价变化：${price["previous_cents"]/100:.2f} → ${price["observed_cents"]/100:.2f}'))
    if price.get('status') in ('below_required','above_required'):
        findings.append(('price_deviation',f'{seller}:{PRICE_BASIS}:{snapshot["revision"]}:{price["observed_cents"]}',f'价格异常：商品价 ${price["item_cents"]/100:.2f} + 运费 ${price["shipping_cents"]/100:.2f} = ${price["observed_cents"]/100:.2f}，偏离指定价 ${price["difference_cents"]/100:+.2f}'))
    if price.get('warning'):
        findings.append(('price_deviation_unverified',f'{seller}:{PRICE_BASIS}:{snapshot["revision"]}:pending',price['warning']+f' 当前合计 ${price["total_cents"]/100:.2f}，指定价 ${price["required_cents"]/100:.2f}。'))
    if result.get('images',{}).get('status')=='changed':
        # Strip changing run file paths from business event identity.
        pixels=[i['features']['pixels'] for i in json.loads(run.observation).get('images',[])]
        signature=hashlib.sha256(json.dumps(pixels).encode()).hexdigest()
        findings.append(('image_change',run.id+':'+signature,'商品画廊图片、顺序或数量发生变化，请查看前后对比。'))
    for match in result.get('reuse',{}).get('findings',[]):
        findings.append(('image_match',match['reference_id'],'发现原图匹配或疑似使用：'+match['reference_name']))
    if run.status in ('partial','failed'):
        findings.append(('collection_issue',run.error or 'partial','监控未完成：'+(run.error or '存在未验证的价格或图片，请查看覆盖情况。')))
    rating=result.get('rating',{})
    if rating.get('alert'):
        findings.append(('rating_change',run.id,f'商品评分变化：{rating["previous_value"]/100:g} → {rating["value"]/100:g} 星；评分数量 {rating.get("previous_count")} → {rating.get("count")}。'))
    variations=result.get('variations',{})
    if variations.get('status') in ('split','suspected_split','parent_changed'):
        kind={'split':'variation_split','suspected_split':'variation_suspected','parent_changed':'parent_change'}[variations['status']]
        size_method = variations.get('method') == 'visible-size-options-v1'
        signature=json.dumps({'missing':variations.get('missing', []),'present':variations.get('present', [])} if size_method else variations.get('parents',{}),sort_keys=True)
        description = ('尺寸变体缺失已复查确认' if kind=='variation_split' else '疑似尺寸变体缺失，待复查') if size_method else ('变体拆分已复查确认' if kind=='variation_split' else '疑似变体拆分，待复查' if kind=='variation_suspected' else '父体变化，所选子体仍在同一组')
        findings.append((kind,str(snapshot.get('expected_children'))+signature,description+'：'+signature))
    recovered=[]
    healthy=[]
    if price.get('status') in ('match','within_tolerance'): healthy+=['price_deviation','price_deviation_unverified']
    if variations.get('status') in ('intact','parent_changed'): healthy+=['variation_split','variation_suspected']
    if variations.get('status')=='intact': healthy+=['parent_change']
    if run.status=='succeeded': healthy+=['collection_issue']
    for existing in session.scalars(select(MonitorEvent).where(MonitorEvent.target_id==target.id,MonitorEvent.kind.in_(healthy),MonitorEvent.handling.in_(('open','in_progress')))):
        existing.handling='resolved';existing.unread=True
        existing.history=json.dumps(json.loads(existing.history)+[{'run_id':run.id,'at':now(),'action':'recovered'}])
        recovered.append(existing.id)
    if recovered: findings.append(('recovery',':'.join(sorted(recovered)),'监控恢复：已重新核实相关价格、变体关系或采集状态，请查看本次检查。'))
    for kind,key,summary in findings:
        event_key=target.id+':'+kind+':'+hashlib.sha256(key.encode()).hexdigest()
        row=session.scalar(select(MonitorEvent).where(MonitorEvent.event_key==event_key))
        if row:
            history=json.loads(row.history)
            if not any(entry.get('run_id')==run.id for entry in history):
                history.append({'run_id':run.id,'at':now(),'business_date':run.business_date,'action':'detected'})
                row.history=json.dumps(history,ensure_ascii=False)
                # One unread reminder per business date; never clear prior workflow on failure.
                if not any(h.get('business_date')==run.business_date for h in history[:-1]): row.unread=True
                if row.handling in ('resolved','ignored'):
                    row.handling='open';row.unread=True
                row.last_run_id=run.id;row.last_seen=now();row.summary=summary
        else:
            row=MonitorEvent(id=str(uuid4()),owner_id=target.owner_id,target_id=target.id,event_key=event_key,
                kind=kind,summary=summary[:500],first_run_id=run.id,last_run_id=run.id,first_seen=now(),last_seen=now(),
                unread=True,handling='open',review='pending',notes='',history=json.dumps([{'run_id':run.id,'at':now(),'business_date':run.business_date,'action':'detected'}]))
            session.add(row)
        from app.monitor_mail import queue_mail
        queue_mail(session,target,row,run,summary)


def _previous_signals(session,run,observation):
    snapshot=json.loads(run.snapshot);rating=variations=None
    variation_seen=False
    for old in session.scalars(select(MonitorRun).where(MonitorRun.target_id==run.target_id,MonitorRun.id!=run.id,MonitorRun.status.in_(('succeeded','partial'))).order_by(MonitorRun.created_at.desc())):
        snap=json.loads(old.snapshot);seen=json.loads(old.observation);result=json.loads(old.result)
        if any(snap.get(k)!=snapshot.get(k) for k in ('platform','item_id','variant')): continue
        if seen.get('observed_at','')>=observation.get('observed_at',''): continue
        if rating is None and result.get('rating',{}).get('value') is not None: rating=result['rating']
        if not variation_seen and all(snap.get(k)==snapshot.get(k) for k in ('expected_children','expected_parent','postal_code')):
            if result.get('variations',{}).get('status') not in (None,'disabled'):
                variation_seen=True
                gap=(datetime.fromisoformat(observation['observed_at'])-datetime.fromisoformat(seen['observed_at'])).total_seconds()
                if gap>=60: variations=result['variations']
        if rating is not None and variation_seen: break
    return rating,variations


def _previous(session,run,observation):
    price=images=None
    current=json.loads(run.snapshot)
    for old in session.scalars(select(MonitorRun).where(MonitorRun.target_id==run.target_id,MonitorRun.id!=run.id,
            MonitorRun.status.in_(('succeeded','partial'))).order_by(MonitorRun.created_at.desc())):
        prior=json.loads(old.snapshot);seen=json.loads(old.observation);result=json.loads(old.result)
        if any(prior.get(k)!=current.get(k) for k in ('platform','item_id','variant','postal_code','seller_id')): continue
        if seen.get('observed_at','')>=observation.get('observed_at',''): continue
        value={'id':old.id,'observation':seen,'result':result}
        if not price and result.get('price',{}).get('basis')==PRICE_BASIS and result.get('price',{}).get('observed_cents') is not None and seen.get('seller_id')==observation.get('seller_id'):
            price=value
        if not images and seen.get('gallery_complete') and seen.get('identity_verified'):
            images=value
        if price and images: break
    return price,images


def process_one(engine,directory,collector=collect,timestamp=None,stop_event=None):
    with ExitStack() as session_stack:
        return _process_one(engine,directory,collector,timestamp,stop_event,session_stack)


def _process_one(engine,directory,collector,timestamp,stop_event,session_stack):
    timestamp=time.time() if timestamp is None else timestamp
    with Session(engine) as session,session.begin():
        # A lost interactive browser cannot be resumed by another worker. Expire
        # its wait as a terminal failure, rather than replaying challenge requests.
        for stale in session.scalars(select(MonitorRun).where(MonitorRun.status=='waiting_for_verification',MonitorRun.lease_until<timestamp).with_for_update(skip_locked=True)):
            stale.status='failed';stale.active_key=None;stale.lease_until=None;stale.updated_at=now()
            stale.error='人工验证会话已过期或服务已重启，请手动重新检查。'
            stale_attempts=json.loads(stale.attempts)
            if stale_attempts: stale_attempts[-1].update(status='failed',finished_at=now(),error=stale.error)
            stale.attempts=json.dumps(stale_attempts,ensure_ascii=False)
            record_events(session,session.get(MonitorTarget,stale.target_id),stale,{})
        # A read-only collection may be retried after a lease expires; preserve attempt history.
        session.execute(update(MonitorRun).where(MonitorRun.status=='running',MonitorRun.lease_until<timestamp).values(
            status='queued',lease_until=None,error='采集中断，将在租约恢复后重试。',updated_at=now()))
        run=session.scalar(select(MonitorRun).where(MonitorRun.status=='queued',MonitorRun.next_attempt<=timestamp)
            .order_by(MonitorRun.created_at).with_for_update(skip_locked=True).limit(1))
        if run is None: return False
        target=session.get(MonitorTarget,run.target_id)
        snapshot=json.loads(run.snapshot)
        browser_session=acquire_browser_session(directory,target.owner_id,snapshot['platform'])
        if browser_session is None:
            waiting=json.loads(run.observation)
            waiting['browser_session_waiting']=True
            run.observation=json.dumps(waiting,ensure_ascii=False)
            run.error=''
            run.next_attempt=timestamp+5
            return True
        session_stack.callback(browser_session.release)
        waiting=json.loads(run.observation)
        if waiting.pop('browser_session_waiting',None):
            run.observation=json.dumps(waiting,ensure_ascii=False)
        old_attempts=json.loads(run.attempts)
        if old_attempts and old_attempts[-1].get('status')=='running':
            old_attempts[-1].update(status='interrupted',finished_at=now())
        if len(old_attempts)>=3:
            run.status='failed';run.active_key=None;run.lease_until=None;run.updated_at=now();run.error='采集重试次数已达3次上限。'
            record_events(session,session.get(MonitorTarget,run.target_id),run,{})
            return True
        lease=timestamp+600
        claimed=session.execute(update(MonitorRun).where(MonitorRun.id==run.id,MonitorRun.status=='queued').values(status='running',lease_until=lease,updated_at=now()))
        if claimed.rowcount!=1: return False
        identifier,target_id,snapshot=run.id,run.target_id,json.loads(run.snapshot)
        old_attempts.append({'started_at':now(),'status':'running'})
        run.attempts=json.dumps(old_attempts)
    root=directory/'competitor-monitor'/target_id
    dest=root/'runs'/identifier
    observation={};result={};failure=None

    def verification(action,detail=None):
        nonlocal lease
        if stop_event is not None and stop_event.is_set():
            raise CollectionError('服务正在停止，人工验证已结束；重启后请手动重新检查。')
        with Session(engine) as session,session.begin():
            live=session.scalar(select(MonitorRun).where(MonitorRun.id==identifier).with_for_update())
            if live is None or live.status not in ('running','waiting_for_verification') or live.lease_until!=lease:
                raise CollectionError('人工验证任务已失效，请刷新后重新检查。')
            target=session.get(MonitorTarget,target_id)
            account=session.get(UserAccount,target.owner_id)
            if target.archived or account is not None and not account.is_active:
                raise CollectionError('监控所属账号或商品不可用，已停止人工验证。')
            data=json.loads(live.observation)
            state=data.get('verification',{})
            if action=='poll': return state.get('action','wait')
            if action=='waiting':
                state={**detail,'state':'waiting','action':'wait','started_at':now()}
                live.status='waiting_for_verification';live.error=''
                lease=datetime.fromisoformat(state['expires_at']).timestamp()+120
                live.lease_until=lease
                data['screenshot']=f'runs/{identifier}/page.jpg'
                audit(session,target,'verification_waiting',{'run_id':identifier,'challenge_id':state['challenge_id']})
            elif action=='still_waiting':
                state.update(state='waiting',action='wait',**detail)
            elif action=='resumed':
                browser_session.mark_verified()
                state.update(state='completed',action='wait',completed_at=now())
                live.status='running';lease=time.time()+600;live.lease_until=lease
                audit(session,target,'verification_resumed',{'run_id':identifier,'challenge_id':state['challenge_id']})
            data['verification']=state
            live.observation=json.dumps(data,ensure_ascii=False);live.updated_at=now()
            attempts=json.loads(live.attempts)
            if attempts:
                history=attempts[-1].setdefault('verification',[])
                history.append({'action':action,'at':now(),'challenge_id':state.get('challenge_id')})
                live.attempts=json.dumps(attempts,ensure_ascii=False)
    try:
        with Session(engine) as session:
            target=session.get(MonitorTarget,target_id)
            account=session.get(UserAccount,target.owner_id)
            if target.archived or account is not None and not account.is_active:
                raise CollectionError('监控已归档或所属账号不可用。')
        parameters = inspect.signature(collector).parameters
        options = {}
        if 'verification' in parameters:
            options['verification'] = verification
        if 'session_profile' in parameters:
            # Server-derived identity only. Profiles are outside downloadable
            # evidence and separated by account, platform and data environment.
            options['session_profile'] = browser_session.profile
        observation=collector(snapshot,dest,**options)
        observation['browser_session']=browser_session.public_info()
        # Enforce identity/context validity even for future collector adapters.
        observation['identity_verified']=bool(observation.get('identity_verified') and observation.get('item_id')==snapshot['item_id'])
        observed_at=datetime.fromisoformat(observation['observed_at'])
        if observed_at.tzinfo is None or abs((datetime.now(timezone.utc)-observed_at).total_seconds())>1800:
            raise CollectionError('采集时间缺失或数据超过30分钟，不能作为当前检查结果。')
        with Session(engine) as session:
            run=session.get(MonitorRun,identifier)
            prior_price,prior_images=_previous(session,run,observation)
            prior_rating,prior_variations=_previous_signals(session,run,observation)
        def read(key):
            if not re.fullmatch(r'(?:references/[0-9a-f-]{36}|runs/[0-9a-f-]{36}/(?:image-\d{3}\.bin|page\.jpg))',key): raise ValueError('证据路径无效。')
            return (root/key).read_bytes()
        result=evaluate(snapshot,observation,prior_price,prior_images,read)
        from app.monitor_signals import evaluate_rating, evaluate_variations
        result['rating']=evaluate_rating(snapshot,observation,prior_rating)
        result['variations']=evaluate_variations(snapshot,observation,prior_variations)
        if result['rating']['status']=='unverified' or result['variations']['status'] in ('unverified','suspected_split') or result['variations'].get('coverage')=='partial':
            result['coverage']='partial'
    except CollectionError as error: failure=error
    except Exception: failure=CollectionError('采集或图片分析未完成，请检查服务日志和来源页面。',True)
    with Session(engine) as session,session.begin():
        run=session.get(MonitorRun,identifier)
        if run.status not in ('running','waiting_for_verification') or run.lease_until!=lease: return True
        attempts=json.loads(run.attempts);attempts[-1].update(finished_at=now(),status='failed' if failure else 'succeeded')
        if failure:
            if (dest/'page.jpg').is_file():
                data=json.loads(run.observation);data['screenshot']=f'runs/{identifier}/page.jpg'
                if data.get('verification'): data['verification'].update(state='ended',message=str(failure))
                run.observation=json.dumps(data,ensure_ascii=False)
            attempts[-1]['error']=str(failure)
            if failure.retryable and len(attempts)<3:
                run.status='queued';run.next_attempt=time.time()+(30 if len(attempts)==1 else 120)
            else: run.status='failed';run.active_key=None
            run.error=str(failure)
        else:
            verification_state=json.loads(run.observation).get('verification')
            if verification_state: observation['verification']=verification_state
            run.observation=json.dumps(observation,ensure_ascii=False);run.result=json.dumps(result,ensure_ascii=False)
            run.status='succeeded' if result['coverage']=='complete' else 'partial';run.active_key=None;run.error=''
        run.attempts=json.dumps(attempts,ensure_ascii=False);run.lease_until=None;run.updated_at=now()
        if run.status in ('succeeded','partial','failed'):
            record_events(session,session.get(MonitorTarget,target_id),run,result)
        if result.get('variations',{}).get('status')=='suspected_split' and run.trigger!='verification':
            target=session.get(MonitorTarget,target_id)
            # A single bounded follow-up; preserve the exact original baseline.
            followup=enqueue(session,target,'variation-confirm:'+run.id,'verification')
            followup.snapshot=run.snapshot;followup.next_attempt=time.time()+120
    return True


class MonitorWorker:
    def __init__(self,engine,directory):
        self.engine,self.directory=engine,directory
        self.event=Event();self.thread=Thread(target=self.run,daemon=True,name='competitor-monitor')
        self.mail_thread=Thread(target=self.run_mail,daemon=True,name='monitor-mail')
        self.discovery_thread=Thread(target=self.run_discovery,daemon=True,name='monitor-discovery')

    def start(self):
        self.thread.start();self.mail_thread.start();self.discovery_thread.start()

    def run_discovery(self):
        import logging
        from sqlalchemy import inspect as schema
        from app.monitor_discovery import process_discovery
        if not schema(self.engine).has_table('monitor_discoveries'): return
        while not self.event.is_set():
            try: worked=process_discovery(self.engine,self.directory,stop_event=self.event)
            except Exception:
                logging.getLogger(__name__).exception('Brand discovery worker failed.')
                worked=False
            self.event.wait(.5 if worked else 5)

    def run_mail(self):
        import logging
        from app.monitor_mail import process_mail
        from sqlalchemy import inspect as schema
        if not schema(self.engine).has_table('monitor_mail_outbox'): return
        while not self.event.is_set():
            try: worked=process_mail(self.engine,self.directory)
            except Exception:
                logging.getLogger(__name__).warning('Monitor mail processing failed; inspect database availability.')
                worked=False
            self.event.wait(.5 if worked else 5)

    def run(self):
        import logging
        while not self.event.is_set():
            try:
                schedule_due(self.engine)
                worked=process_one(self.engine,self.directory,stop_event=self.event)
            except Exception:
                logging.getLogger(__name__).exception('Competitor monitor worker failed.')
                worked=False
            self.event.wait(.5 if worked else 5)

    def stop(self):
        self.event.set();self.thread.join(timeout=2);self.mail_thread.join(timeout=2);self.discovery_thread.join(timeout=2)
