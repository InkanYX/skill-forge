"""Encrypted SMTP configuration, private recipients and durable deduplicated mail."""
import json
import re
import smtplib
import ssl
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database import AdminSetting, AdminAudit, UserAccount
from app.model_configs import FileConfigStore
from app.competitor_monitor_models import MonitorMailPreference, MonitorMail

KINDS = {'price_change','price_deviation','price_deviation_unverified','image_change','image_match',
         'collection_issue','rating_change','variation_split','variation_suspected','parent_change','recovery'}


def now():
    return datetime.now(timezone.utc).isoformat()


def email_valid(value):
    value = value.strip()
    if value and (len(value)>254 or not re.fullmatch(r'[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+',value)):
        raise ValueError('请输入一个有效的邮箱地址。')
    return value


class MailInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(default=0,ge=0)
    enabled: bool = False
    host: str = Field(default='smtp.exmail.qq.com',max_length=253)
    port: int = Field(default=465,ge=1,le=65535)
    security: str = Field(default='ssl',pattern='^(ssl|starttls)$')
    username: str = Field(default='',max_length=254)
    sender: str = Field(default='',max_length=254)
    password: SecretStr | None = None

    @field_validator('host')
    @classmethod
    def host_valid(cls,value):
        if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?',value):
            raise ValueError('SMTP 地址只填写主机名，不带协议或路径。')
        return value

    @field_validator('username','sender')
    @classmethod
    def address_valid(cls,value): return email_valid(value)


class PreferenceInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(default='',max_length=254)
    enabled: bool = False
    kinds: list[str] = Field(default_factory=lambda:sorted(KINDS),max_length=20)

    @field_validator('email')
    @classmethod
    def address_valid(cls,value): return email_valid(value)

    @field_validator('kinds')
    @classmethod
    def kinds_valid(cls,values):
        if set(values)-KINDS: raise ValueError('未知的提醒类型。')
        return sorted(set(values))


def config(session):
    row = session.get(AdminSetting,'monitor_smtp')
    return json.loads(row.content) if row else {}, row.revision if row else 0


def queue_mail(session,target,event,run,summary):
    pref = session.get(MonitorMailPreference,target.owner_id)
    settings,_ = config(session)
    if not settings.get('enabled') or not pref or not pref.enabled or not pref.email or event.kind not in json.loads(pref.kinds):
        return
    # One message for the lifetime of an event episode; recovery closes the episode.
    episode=sum(entry.get('action')=='recovered' for entry in json.loads(event.history))
    delivery_key = event.id + ':' + str(episode)
    if session.scalar(select(MonitorMail.id).where(MonitorMail.delivery_key==delivery_key)):
        return
    snapshot=json.loads(run.snapshot)
    price=json.loads(run.result).get('price',{})
    cost=''
    if price.get('total_cents') is not None:
        cost=f'\n商品价：${price["item_cents"]/100:.2f}\n运费：${price["shipping_cents"]/100:.2f}\n含运费总价：${price["total_cents"]/100:.2f}'
        if price.get('required_cents') is not None: cost+=f'\n指定总价：${price["required_cents"]/100:.2f}'
    session.add(MonitorMail(id=str(uuid4()),owner_id=target.owner_id,delivery_key=delivery_key,event_id=event.id,
        recipient=pref.email,subject=('【竞品监控】'+target.title).replace('\r',' ').replace('\n',' ')[:200],
        body=f'{target.title}\n{summary}\n商品链接：{snapshot["url"]}\n检查时间：{run.updated_at}{cost}\n\n请登录电商运营工作台查看证据和处理异常。',
        kind=event.kind,status='queued',attempts=0,next_attempt=0,error='',created_at=now(),sent_at=''))


class DeliveryError(Exception):
    def __init__(self,message,uncertain=False):
        super().__init__(message)
        self.uncertain=uncertain


def send_smtp(settings,password,recipient,subject,body,message_id):
    message=EmailMessage()
    message['From']=settings['sender'];message['To']=recipient;message['Subject']=subject
    message['Message-ID']=f'<{message_id}@{settings["sender"].split("@")[-1]}>'
    message.set_content(body)
    client=None;submitted=False
    try:
        context=ssl.create_default_context()
        if settings['security']=='ssl':
            client=smtplib.SMTP_SSL(settings['host'],settings['port'],timeout=15,context=context)
        else:
            client=smtplib.SMTP(settings['host'],settings['port'],timeout=15)
            client.ehlo();client.starttls(context=context);client.ehlo()
        client.login(settings['username'],password)
        submitted=True
        client.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise DeliveryError('SMTP 鉴权失败，请管理员检查账号、授权码及客户端权限。') from None
    except (smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused):
        raise DeliveryError('SMTP 拒绝发件人或收件人，请检查邮箱配置。') from None
    except Exception:
        raise DeliveryError('邮件提交结果不明确，请先核对邮箱，系统不会自动重复发送。' if submitted else 'SMTP 连接或加密失败，请检查服务器、端口和网络。',submitted) from None
    finally:
        if client:
            try: client.close()
            except Exception: pass


def process_mail(engine,directory,sender=send_smtp,timestamp=None):
    timestamp=time.time() if timestamp is None else timestamp
    with Session(engine) as session,session.begin():
        session.execute(update(MonitorMail).where(MonitorMail.status=='sending',MonitorMail.lease_until<timestamp).values(
            status='uncertain',lease_until=None,error='发送过程中断，结果不明确；请先核对收件箱，未自动重发。'))
        row=session.scalar(select(MonitorMail).where(MonitorMail.status=='queued',MonitorMail.next_attempt<=timestamp).order_by(MonitorMail.created_at).with_for_update(skip_locked=True).limit(1))
        if not row: return False
        settings,_=config(session)
        pref=session.get(MonitorMailPreference,row.owner_id)
        user=session.get(UserAccount,row.owner_id)
        if not settings.get('enabled') or not pref or not pref.enabled or pref.email!=row.recipient or (row.kind!='test' and row.kind not in json.loads(pref.kinds)) or not user or not user.is_active:
            row.status='cancelled';row.error='通知配置或收件账号已更改，已取消。';return True
        row.status='sending';row.attempts+=1;row.lease_until=timestamp+120
        identifier,recipient,subject,body=row.id,row.recipient,row.subject,row.body
    failure=None
    try:
        store=FileConfigStore(directory/'admin-integrations')
        if not store.key_path.is_file(): raise DeliveryError('邮件配置的加密文件缺失，请恢复后重试。')
        try: password=store._cipher().decrypt(settings['encrypted_password'].encode()).decode()
        except Exception: raise DeliveryError('邮件凭证无法解密，请管理员重新配置。') from None
        sender(settings,password,recipient,subject,body,identifier)
    except DeliveryError as error: failure=error
    except Exception: failure=DeliveryError('邮件发送结果不明确，请检查收件箱。',True)
    with Session(engine) as session,session.begin():
        row=session.get(MonitorMail,identifier)
        row.lease_until=None
        if failure:
            # Explicit rejection/auth failure and ambiguous submissions are terminal.
            row.status='uncertain' if failure.uncertain else 'failed';row.error=str(failure)
        else: row.status='sent';row.sent_at=now();row.error=''
    return True


def build_mail_router(engine,directory):
    router=APIRouter(prefix='/api/competitor-monitor/notifications',tags=['monitor-notifications'])

    def admin(request):
        if not getattr(request.state,'user',None) or request.state.user.get('role')!='admin': raise HTTPException(403,'仅管理员可以配置发件邮箱。')

    @router.get('')
    def read(request:Request):
        with Session(engine) as session:
            settings,revision=config(session)
            pref=session.get(MonitorMailPreference,request.state.image_owner)
            is_admin=bool(getattr(request.state,'user',None) and request.state.user.get('role')=='admin')
            safe={k:v for k,v in settings.items() if k!='encrypted_password'} if is_admin else None
            return {'is_admin':is_admin,'smtp_ready':bool(settings.get('enabled') and settings.get('encrypted_password')),
                    'smtp':{**(safe or MailInput().model_dump(exclude={'password'})),'revision':revision,'has_password':bool(settings.get('encrypted_password'))} if is_admin else None,
                    'preference':{'email':pref.email,'enabled':pref.enabled,'kinds':json.loads(pref.kinds)} if pref else PreferenceInput().model_dump(),
                    'deliveries':[{k:getattr(row,k) for k in ('id','recipient','subject','status','attempts','error','created_at','sent_at')} for row in session.scalars(select(MonitorMail).where(MonitorMail.owner_id==request.state.image_owner).order_by(MonitorMail.created_at.desc()).limit(50))]}

    @router.put('/smtp')
    def save(body:MailInput,request:Request):
        admin(request)
        with Session(engine) as session,session.begin():
            row=session.get(AdminSetting,'monitor_smtp',with_for_update=True)
            old,revision=config(session)
            if revision!=body.revision: raise HTTPException(409,'SMTP 配置已更新，请刷新后保存。')
            password=body.password.get_secret_value() if body.password else ''
            if password and (len(password)>4096 or any(c in password for c in '\r\n')): raise HTTPException(422,'授权码格式不正确。')
            encrypted=old.get('encrypted_password','')
            if password:
                store=FileConfigStore(directory/'admin-integrations')
                from app.database import AdminIntegration
                if not store.key_path.is_file() and (encrypted or session.scalar(select(AdminIntegration.id).where(AdminIntegration.encrypted_key!=''))): raise HTTPException(503,'原加密文件缺失，请恢复后再保存。')
                encrypted=store._cipher().encrypt(password.encode()).decode()
            if body.enabled and (not encrypted or not body.sender or not body.username): raise HTTPException(422,'启用前请完整填写发件账号、邮箱及授权码。')
            content={**body.model_dump(exclude={'password','revision'}),'encrypted_password':encrypted}
            if row: row.content=json.dumps(content);row.revision+=1
            else: session.add(AdminSetting(id='monitor_smtp',content=json.dumps(content),revision=1))
            session.add(AdminAudit(id=str(uuid4()),actor_id=request.state.user['id'],action='monitor.smtp.update',target='monitor_smtp',detail=json.dumps({'enabled':body.enabled,'password_replaced':bool(password)}),created_at=now()))
        return {'saved':True}

    @router.put('/preference')
    def preference(body:PreferenceInput,request:Request):
        if body.enabled and (not body.email or not body.kinds): raise HTTPException(422,'启用前请填写收件邮箱并选择提醒类型。')
        with Session(engine) as session,session.begin():
            row=session.get(MonitorMailPreference,request.state.image_owner)
            if not row: row=MonitorMailPreference(id=request.state.image_owner,owner_id=request.state.image_owner);session.add(row)
            row.email=body.email;row.enabled=body.enabled;row.kinds=json.dumps(body.kinds)
        return {'saved':True}

    @router.post('/test',status_code=202)
    def test(request:Request):
        with Session(engine) as session,session.begin():
            pref=session.get(MonitorMailPreference,request.state.image_owner)
            settings,_=config(session)
            if not settings.get('enabled') or not pref or not pref.enabled or not pref.email: raise HTTPException(422,'请先保存并启用发件配置及个人收件设置。')
            recent=session.scalar(select(MonitorMail).where(MonitorMail.owner_id==request.state.image_owner,MonitorMail.kind=='test',MonitorMail.next_attempt>time.time()-60))
            if recent: raise HTTPException(429,'测试邮件每分钟最多发送一次。')
            identifier=str(uuid4())
            session.add(MonitorMail(id=identifier,owner_id=request.state.image_owner,delivery_key='test:'+identifier,event_id='',
                recipient=pref.email,subject='【电商运营工作台】监控通知测试',body='这是一封由你主动请求的测试邮件。收到此邮件表示 SMTP 已可提交消息。',kind='test',status='queued',attempts=0,next_attempt=time.time(),created_at=now(),sent_at='',error=''))
        return {'queued':True}

    return router
