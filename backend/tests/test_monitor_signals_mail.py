import json
import time
from datetime import datetime,timedelta,timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_auth import accounts,member
from test_competitor_monitor import create,queue,collector,BASE
from app.monitor_signals import rating_value,count_value,variation_data,evaluate_rating,evaluate_variations,read_signals
from app.monitor_engine import process_one
from app.monitor_mail import process_mail,DeliveryError
from app.competitor_monitor_models import MonitorRun,MonitorEvent,MonitorMail
from app.database import AdminSetting

CHILDREN=['B012345678','B012345679']
PARENT='B012345670'
OTHER='B012345671'


def test_product_scoped_variation_and_rating_parsing():
    script=json.dumps({'dimensionToAsinMap':{'0':CHILDREN[0],'1':CHILDREN[1]},'parentAsin':PARENT})
    assert variation_data([script],CHILDREN[0])['parent']==PARENT
    assert variation_data([script],'B099999999')['parent'] is None
    assert variation_data([script],CHILDREN[0],OTHER)['parent'] is None
    assert variation_data(['window.executeAnything()'],CHILDREN[0])['verified'] is False
    assert rating_value('4.5 out of 5 stars')==450
    assert rating_value('5.1 out of 5 stars') is None
    assert count_value('1,234 ratings')==1234
    assert count_value('1.2K ratings') is None


def test_ratings_same_scope_threshold_and_unknown():
    snapshot={'monitor_rating':True,'rating_threshold':10}
    previous={'value':450,'count':100,'scope':PARENT}
    observation={'identity_verified':True,'rating':{'value':440,'count':110,'scope':PARENT}}
    assert evaluate_rating(snapshot,observation,previous)['alert']
    observation['rating']['value']=449
    assert not evaluate_rating(snapshot,observation,previous)['alert']
    observation['rating']['scope']=OTHER
    assert evaluate_rating(snapshot,observation,previous)['status']=='baseline'
    observation['rating']['value']=None
    assert evaluate_rating(snapshot,observation,previous)['status']=='unverified'


def test_unverified_variant_keeps_captured_rating_without_alert_or_baseline():
    snapshot={'monitor_rating':True,'rating_threshold':10}
    observation={'identity_verified':False,'rating':{'value':470,'count':31,'count_kind':'review','scope':PARENT}}
    result=evaluate_rating(snapshot,observation,{'value':450,'count':25,'scope':PARENT})
    assert result['status']=='unverified'
    assert result['count']==31 and result['value']==470
    assert not result.get('alert') and 'delta' not in result


def test_variation_requires_explicit_parent_and_repeat():
    snapshot={'monitor_variations':True,'expected_children':CHILDREN,'expected_parent':PARENT}
    observation={'variations':{CHILDREN[0]:{'parent':PARENT,'verified':True}}}
    assert evaluate_variations(snapshot,observation)['status']=='unverified'
    observation['variations'][CHILDREN[1]]={'parent':OTHER,'verified':True}
    first=evaluate_variations(snapshot,observation)
    assert first['status']=='suspected_split'
    assert evaluate_variations(snapshot,observation,first)['status']=='split'
    observation['variations'][CHILDREN[0]]['parent']=OTHER
    assert evaluate_variations(snapshot,observation)['status']=='parent_changed'


def signal_collector(rating=450,split=False,age=0):
    def collect(snapshot,destination):
        value=collector()(snapshot,destination)
        value.update(observed_at=(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat(),
            rating={'value':rating,'count':100,'scope':PARENT},
            variations={CHILDREN[0]:{'verified':True,'parent':PARENT},CHILDREN[1]:{'verified':True,'parent':OTHER if split else PARENT}})
        return value
    return collect


def test_bounded_split_confirmation_and_recovery(accounts):
    client,_,engine,directory=accounts
    target=create(client,monitor_rating=True,monitor_variations=True,expected_children=CHILDREN,expected_parent=PARENT)
    queue(client,target)
    assert process_one(engine,directory,collector=signal_collector(split=True,age=180))
    with Session(engine) as session:
        runs=list(session.scalars(select(MonitorRun).order_by(MonitorRun.created_at)))
        assert len(runs)==2
        assert runs[1].trigger=='verification'
        assert runs[0].snapshot==runs[1].snapshot
        follow_id=runs[1].id
    assert process_one(engine,directory,collector=signal_collector(split=True),timestamp=time.time()+121)
    with Session(engine) as session:
        assert json.loads(session.get(MonitorRun,follow_id).result)['variations']['status']=='split'
        assert len(list(session.scalars(select(MonitorRun))))==2
        assert session.scalar(select(MonitorEvent).where(MonitorEvent.kind=='variation_split'))
    queue(client,target)
    process_one(engine,directory,collector=signal_collector())
    with Session(engine) as session:
        assert session.scalar(select(MonitorEvent).where(MonitorEvent.kind=='variation_split')).handling=='resolved'
        assert session.scalar(select(MonitorEvent).where(MonitorEvent.kind=='recovery'))


def setup_mail(accounts):
    client,_,engine,directory=accounts
    assert client.put(BASE+'/notifications/smtp',json={'enabled':True,'username':'alerts@example.com','sender':'alerts@example.com','password':'fixture-private-password'}).status_code==200
    assert client.put(BASE+'/notifications/preference',json={'enabled':True,'email':'owner@example.com'}).status_code==200
    return client,engine,directory


def test_smtp_secret_private_recipient_test_and_delivery(accounts):
    client,engine,directory=setup_mail(accounts)
    other,_=member(accounts,'mail-other')
    response=client.get(BASE+'/notifications').json()
    assert response['smtp']['has_password']
    assert 'fixture-private-password' not in json.dumps(response)
    assert other.get(BASE+'/notifications').json()['smtp'] is None
    assert other.get(BASE+'/notifications').json()['preference']['email']==''
    assert other.put(BASE+'/notifications/smtp',json={'enabled':False}).status_code==403
    with Session(engine) as session:
        assert 'fixture-private-password' not in session.get(AdminSetting,'monitor_smtp').content
    assert client.post(BASE+'/notifications/test',json={}).status_code==202
    assert client.post(BASE+'/notifications/test',json={}).status_code==429
    sent=[]
    def sender(settings,password,recipient,subject,body,message_id):
        assert password=='fixture-private-password'
        sent.append(recipient)
    process_mail(engine,directory,sender=sender)
    assert sent==['owner@example.com']
    assert client.get(BASE+'/notifications').json()['deliveries'][0]['status']=='sent'
    assert other.get(BASE+'/notifications').json()['deliveries']==[]
    # Blanking the password preserves the previous encrypted secret.
    assert client.put(BASE+'/notifications/smtp',json={'revision':1,'enabled':True,'username':'alerts@example.com','sender':'alerts@example.com'}).status_code==200
    assert client.get(BASE+'/notifications').json()['smtp']['has_password']


def test_alert_dedup_recovery_and_ambiguous_mail(accounts):
    client,engine,directory=setup_mail(accounts)
    target=create(client,required_price='100.00')
    for _ in range(2):
        queue(client,target);process_one(engine,directory,collector=collector('$110.00'))
    with Session(engine) as session:
        assert len(list(session.scalars(select(MonitorMail).where(MonitorMail.kind=='price_deviation'))))==1
    queue(client,target);process_one(engine,directory,collector=collector('$100.00'))
    queue(client,target);process_one(engine,directory,collector=collector('$110.00'))
    with Session(engine) as session:
        assert len(list(session.scalars(select(MonitorMail).where(MonitorMail.kind=='price_deviation'))))==2
        assert session.scalar(select(MonitorMail).where(MonitorMail.kind=='recovery'))
    def ambiguous(*args): raise DeliveryError('提交超时，结果不明确。',True)
    assert process_mail(engine,directory,sender=ambiguous)
    with Session(engine) as session:
        assert session.scalar(select(MonitorMail).where(MonitorMail.status=='uncertain'))


def test_disabled_recipient_cancels_pending_mail(accounts):
    client,engine,directory=setup_mail(accounts)
    client.post(BASE+'/notifications/test',json={})
    client.put(BASE+'/notifications/preference',json={'enabled':False,'email':'owner@example.com'})
    def never(*args): raise AssertionError('Disabled recipient must not receive mail')
    process_mail(engine,directory,sender=never)
    assert client.get(BASE+'/notifications').json()['deliveries'][0]['status']=='cancelled'


def test_invalid_variation_baseline_rejected(accounts):
    client,_,_,_=accounts
    body={'title':'test','url':'https://www.walmart.com/ip/123','postal_code':'10001','monitor_variations':True,'expected_children':CHILDREN}
    assert client.post(BASE+'/targets',json=body).status_code==422


def test_smtp_transport_tls_and_ambiguous_submit(monkeypatch):
    import smtplib,ssl
    from app.monitor_mail import send_smtp
    messages=[]
    class Client:
        def __init__(self,host,port,timeout,context):
            assert host=='smtp.example.com' and port==465
            assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
        def login(self,username,password): assert password=='fixture'
        def send_message(self,message): messages.append(message)
        def close(self): pass
    monkeypatch.setattr(smtplib,'SMTP_SSL',Client)
    settings={'host':'smtp.example.com','port':465,'security':'ssl','username':'alerts@example.com','sender':'alerts@example.com'}
    send_smtp(settings,'fixture','owner@example.com','评分提醒','测试正文','fixture-id')
    assert messages[0]['To']=='owner@example.com'
    assert messages[0]['Message-ID']=='<fixture-id@example.com>'
    def interrupted(*args): raise TimeoutError()
    monkeypatch.setattr(Client,'send_message',interrupted)
    with pytest.raises(DeliveryError) as error: send_smtp(settings,'fixture','owner@example.com','测试','正文','fixture-id')
    assert error.value.uncertain


def test_enable_notifications_after_existing_alert(accounts):
    client,_,engine,directory=accounts
    target=create(client,required_price='100.00')
    queue(client,target);process_one(engine,directory,collector=collector('$110.00'))
    setup_mail(accounts)
    queue(client,target);process_one(engine,directory,collector=collector('$110.00'))
    queue(client,target);process_one(engine,directory,collector=collector('$110.00'))
    with Session(engine) as session:
        assert len(list(session.scalars(select(MonitorMail).where(MonitorMail.kind=='price_deviation'))))==1


def test_product_rating_not_recommendation(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as driver:
        browser=driver.chromium.launch(headless=True,channel='msedge')
        try:
            page=browser.new_page()
            page.set_content('<script type="application/ld+json">'+json.dumps([
                {'@type':'Product','sku':'B099999999','aggregateRating':{'ratingValue':1,'ratingCount':999}},
                {'@type':'Product','sku':CHILDREN[0],'aggregateRating':{'ratingValue':4.6,'ratingCount':345}}
            ])+'</script>')
            assert read_signals(page,'amazon',CHILDREN[0])['rating']['value']==460
        finally: browser.close()
