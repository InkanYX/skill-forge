import io
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session
from openpyxl import load_workbook

from test_auth import accounts, member
from app.competitor_monitor_models import MonitorTarget, MonitorRun, MonitorEvent
from app.competitor_monitor import TargetInput
from app.monitor_collector import product_url, CollectionError, read_product
from app.monitor_engine import cents, display_price, due_at, next_due, enqueue, process_one, schedule_due, evaluate, LOCAL, now
from app.monitor_images import features, compare_gallery, compare_references

BASE='/api/competitor-monitor'
BODY={'title':'车棚监控','url':'https://www.amazon.com/dp/B012345678?tag=discard','postal_code':'10001'}


def test_verification_status_fits_postgresql_column():
    assert MonitorRun.__table__.c.status.type.length >= len('waiting_for_verification')


def create(client, **extra):
    response=client.post(BASE+'/targets',json={**BODY,**extra})
    assert response.status_code==201,response.text
    return response.json()


def queue(client,target,key=None):
    response=client.post(BASE+'/targets/'+target['id']+'/runs',json={'request_id':key or str(uuid4())})
    assert response.status_code==202,response.text
    return response.json()


def png(color='red'):
    image=Image.new('RGB',(320,320),color)
    ImageDraw.Draw(image).rectangle((40,40,240,250),outline='black',width=4)
    stream=io.BytesIO();image.save(stream,'PNG');return stream.getvalue()


def collector(price='$109.99',color='red',complete=True,seller='SELLER'):
    def collect(snapshot,destination):
        destination.mkdir(parents=True,exist_ok=True)
        raw=png(color);(destination/'image-001.bin').write_bytes(raw)
        return {'observed_at':now(),'item_id':snapshot['item_id'],'identity_verified':True,'context_verified':True,
            'raw_price':price,'currency':'USD','seller_id':seller,'seller':seller,'gallery_complete':complete,
            'shipping_fee':{'status':'free','cents':0,'raw_text':'Free shipping'},
            'images':[{'position':1,'file':f'runs/{destination.name}/image-001.bin','features':features(raw)}]}
    return collect


@pytest.mark.parametrize('url,platform,identifier',[
    ('https://amazon.com/a-name/dp/b012345678/ref=x?x=2','amazon','B012345678'),
    ('https://www.amazon.com/gp/product/B012345678','amazon','B012345678'),
    ('https://www.walmart.com/ip/portable-carport/123456789?x=1','walmart','123456789'),
])
def test_canonical_urls(url,platform,identifier):
    p,i,result=product_url(url);assert (p,i)==(platform,identifier);assert '?' not in result


@pytest.mark.parametrize('url',['http://www.amazon.com/dp/B012345678','https://amazon.com.evil.test/dp/B012345678',
    'https://user:pass@amazon.com/dp/B012345678','https://127.0.0.1/ip/123','https://www.amazon.com:8000/dp/B012345678',
    'https://www.walmart.com/search?q=product','https://www.amazon.com/dp/TOOSHORT'])
def test_unsafe_or_non_product_urls(url):
    with pytest.raises(ValueError): product_url(url)


def test_exact_decimal_prices_and_time():
    assert cents('109.99')==10999
    assert display_price('Now $1,099.99')==109999
    assert display_price('$100 - $200') is None
    for value in ('0','-1','NaN','Infinity','1.001',True):
        with pytest.raises(ValueError): cents(value)
    assert TargetInput(**BODY,required_price='12.30').required_price=='12.30'
    today=datetime(2026,12,8,9,29,tzinfo=LOCAL)
    assert next_due('09:30',today.timestamp())==today.replace(minute=30).timestamp()
    assert next_due('09:30',today.replace(minute=30).timestamp())==today.replace(day=9,minute=30).timestamp()


def test_private_crud_schedule_gate_and_archive(accounts):
    admin,_,_,_=accounts
    alice,_=member(accounts,'alice');bob,_=member(accounts,'bob')
    target=create(alice)
    assert target['platform']=='amazon' and not target['can_schedule']
    path=BASE+'/targets/'+target['id']
    for other in (admin,bob):
        assert other.get(BASE+'/targets').json()==[]
        assert other.get(path).status_code==404
        assert other.post(path+'/runs',json={'request_id':str(uuid4())}).status_code==404
        assert other.get(path+'/export').status_code==404
    body={**BODY,'enabled':True,'revision':target['revision']}
    assert alice.put(path,json=body).status_code==409
    assert alice.put(path,json={**body,'enabled':False,'revision':99}).status_code==409
    assert alice.delete(path).status_code==200
    assert alice.get(BASE+'/targets').json()==[]


def test_team_read_only_monitoring_and_owner_scoped_mutations(accounts):
    admin,_,engine,directory=accounts
    alice,alice_id=member(accounts,'team-alice');bob,_=member(accounts,'team-bob')
    target=create(alice)
    path=BASE+'/targets/'+target['id']
    run=queue(alice,target)
    assert process_one(engine,directory,collector())
    ref=alice.post(path+'/references',files={'file':('product.png',png(),'image/png')}).json()['references'][0]
    for viewer in (bob,admin):
        assert viewer.get(BASE+'/targets').json()==[]
        rows=viewer.get(BASE+'/targets?scope=team').json()
        row=next(r for r in rows if r['id']==target['id'])
        assert row['owner']['username']=='team-alice'
        assert row['owner']['name'] and not row['can_manage']
        assert 'password_hash' not in str(row)
        detail=viewer.get(path+'?scope=team').json()
        assert detail['runs'][0]['id']==run['id']
        assert 'audits' not in detail
        for evidence in (detail['runs'][0]['observation']['images'][0]['preview_url'],detail['references'][0]['preview_url']):
            assert viewer.get(evidence).status_code==200
            assert viewer.get(evidence.replace('scope=team','scope=mine')).status_code==404
        assert viewer.get(path+'/export?scope=team').status_code==200
        assert viewer.put(path+'?scope=team',json={**BODY,'revision':target['revision']}).status_code==404
        assert viewer.post(path+'/runs?scope=team',json={'request_id':str(uuid4())}).status_code==404
        assert viewer.delete(path+'?scope=team').status_code==404
        assert viewer.delete(path+'/references/'+ref['id']+'?scope=team').status_code==404
    assert alice.get(path+'?scope=team').json()['can_manage']
    assert alice.get(BASE+'/targets?scope=team').json()[0]['owner']['id']==alice_id['id']
    assert bob.get(BASE+'/targets?scope=invalid').status_code==422
    assert bob.get(path+'?scope=invalid').status_code==422
    assert alice.delete(path).status_code==200
    assert bob.get(path+'?scope=team').status_code==404
    assert bob.get(BASE+'/targets?scope=team').json()==[]


def test_amazon_continue_shopping_is_manual_gate_not_product_timeout(tmp_path):
    from playwright.sync_api import sync_playwright
    from app.monitor_collector import human_challenge,wait_product_page,wait_for_human
    with sync_playwright() as driver:
        browser=driver.chromium.launch(headless=True,channel='msedge')
        try:
            page=browser.new_page()
            page.set_content('<body>Click the button below to continue shopping<button>Continue shopping</button></body>')
            assert human_challenge(page)
            assert wait_product_page(page,'amazon',timeout=1000) is False
            with pytest.raises(CollectionError,match='人工验证'):
                wait_for_human(page,tmp_path,None,enabled=False)
            actions=[]
            def verification(action,data=None):
                actions.append(action)
                if action=='waiting': assert 'Continue shopping' in data['message']
                if action=='poll':
                    # A fixture stands in for the human completing the access gate.
                    page.set_content('<body><h1 id="productTitle">Product</h1><input id="ASIN" value="B012345678"></body>')
                    return 'continue'
            wait_for_human(page,tmp_path,verification,enabled=True)
            assert actions==['waiting','poll','resumed']
            assert wait_product_page(page,'amazon',timeout=1000)
            page.set_content('<body><h1 id="productTitle">Product</h1><p>Click the button below to continue shopping</p></body>')
            assert not human_challenge(page)
            page.set_content('<body>Sorry, product unavailable.</body>')
            with pytest.raises(CollectionError,match='商品内容未加载'):
                wait_product_page(page,'amazon',timeout=400)
        finally: browser.close()


def test_monitor_team_read_does_not_expose_mail_or_allow_team_writes(accounts):
    from fastapi import HTTPException
    from app.authorization import principal
    from app.competitor_monitor_models import MonitorMailPreference
    _,_,engine,_=accounts
    alice,alice_user=member(accounts,'scope-alice');_,bob_user=member(accounts,'scope-bob')
    target=create(alice)
    with Session(engine) as session,session.begin():
        session.add(MonitorMailPreference(id=str(uuid4()),owner_id=alice_user['id'],email='private@example.com',enabled=False,kinds='[]'))
    token=principal.set(bob_user)
    try:
        with Session(engine) as session:
            assert session.scalars(select(MonitorMailPreference).execution_options(monitor_team_read=True)).all()==[]
            row=session.scalar(select(MonitorTarget).where(MonitorTarget.id==target['id']).execution_options(monitor_team_read=True))
            assert row is not None
            row.title='Cannot edit a colleague'
            with pytest.raises(HTTPException) as error:session.flush()
            assert error.value.status_code==403
    finally:principal.reset(token)


def test_baseline_change_partial_failure_and_export(accounts):
    client,_,engine,directory=accounts
    target=create(client,required_price='110.00',sku='=unsafe')
    path=BASE+'/targets/'+target['id']
    key=str(uuid4());first=queue(client,target,key)
    assert queue(client,target,key)['id']==first['id']
    assert queue(client,target)['id']==first['id']
    assert process_one(engine,directory,collector())
    data=client.get(path).json();assert data['latest']['status']=='succeeded' and data['can_schedule']
    assert data['latest']['result']['images']['status']=='baseline'
    enabled=client.put(path,json={**BODY,'required_price':'110.00','sku':'=unsafe','enabled':True,'revision':data['revision']})
    assert enabled.status_code==200,enabled.text
    queue(client,target);assert process_one(engine,directory,collector('$99.99','blue'))
    data=client.get(path).json();result=data['latest']['result']
    assert result['price']['change_cents']==-1000 and result['images']['status']=='changed'
    assert {event['kind'] for event in data['events']} >= {'price_change','price_deviation','image_change'}
    evidence=data['latest']['observation']['images'][0]['preview_url']
    preview=client.get(evidence);assert preview.status_code==200 and preview.headers['content-type']=='image/jpeg'
    other,_=member(accounts,'viewer');assert other.get(evidence).status_code==404
    queue(client,target);assert process_one(engine,directory,collector('bad','green',False))
    data=client.get(path).json();assert data['latest']['status']=='partial'
    assert data['latest']['result']['price']['status']=='unverified'
    assert data['latest']['result']['images']['status']=='unverified'
    queue(client,target);assert process_one(engine,directory,collector('$99.99','blue'))
    data=client.get(path).json();assert data['latest']['result']['images']['status']=='unchanged'
    assert data['latest']['result']['price']['change_cents']==0
    event=data['events'][0]
    reviewed=client.patch(BASE+'/events/'+event['id'],json={'handling':'in_progress','review':'needs_more_evidence','notes':'核对中'})
    assert reviewed.status_code==200
    sheet=load_workbook(io.BytesIO(client.get(path+'/export').content))
    assert sheet.sheetnames==['检查明细','图片命中','任务与口径','评分与变体']
    rows=list(sheet['检查明细'].values)
    assert rows[1][5]=="'=unsafe" and isinstance(rows[1][10],float)
    assert client.get(path+'/export?start=2026-12-08&end=2026-12-01').status_code==422


def test_bounded_retries_fatal_blocks_and_continuation(accounts):
    client,_,engine,directory=accounts
    target=create(client);queue(client,target)
    def fail(*_): raise CollectionError('timeout',True)
    for attempt in range(3):
        assert process_one(engine,directory,fail,timestamp=datetime.now(timezone.utc).timestamp()+attempt*1000)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['latest']['status']=='failed' and len(detail['latest']['attempts'])==3
    second=create(client,title='另一个商品',url='https://www.walmart.com/ip/123456789')
    queue(client,second)
    def block(*_): raise CollectionError('验证码')
    assert process_one(engine,directory,block)
    assert client.get(BASE+'/targets/'+second['id']).json()['latest']['status']=='failed'
    assert not process_one(engine,directory,block)
    queue(client,target);assert process_one(engine,directory,collector())


def test_schedule_catchup_and_idempotency(accounts):
    client,_,engine,_=accounts
    target=create(client)
    clock=datetime(2026,12,8,10,0,tzinfo=LOCAL)
    with Session(engine) as session,session.begin():
        row=session.get(MonitorTarget,target['id']);row.enabled=True
        row.next_due=due_at(clock.date()-timedelta(days=3),'09:30')
    assert schedule_due(engine,clock.timestamp())==1
    assert schedule_due(engine,clock.timestamp())==0
    data=client.get(BASE+'/targets/'+target['id']).json()['latest']
    assert data['business_date']=='2026-12-08'
    assert data['missed_dates']==['2026-12-05','2026-12-06','2026-12-07']


def test_reference_versions_and_precise_matching(accounts):
    client,_,engine,directory=accounts;target=create(client)
    path=BASE+'/targets/'+target['id'];raw=png()
    first=client.post(path+'/references',files={'file':('original.png',raw,'image/png')})
    assert first.status_code==201,first.text
    assert client.post(path+'/references',files={'file':('original.png',raw,'image/png')}).status_code==409
    job=queue(client,target)
    ref=first.json()['references'][0]
    assert client.delete(path+'/references/'+ref['id']).status_code==200
    assert process_one(engine,directory,collector())
    result=client.get(path).json()['latest']['result']['reuse']
    assert result['status']=='exact_match'
    assert result['findings'][0]['reference_id']==ref['id']
    with Session(engine) as session:
        row=session.get(MonitorRun,job['id']);assert json.loads(row.snapshot)['references'][0]['id']==ref['id']


def test_incomplete_gallery_never_reports_no_change():
    raw=png();f=features(raw);image={'file':'i','features':f}
    assert compare_gallery({'images':[image],'gallery_complete':False},{'images':[image],'gallery_complete':True})['status']=='unverified'
    snap={'references':[{'id':'r','name':'source','digest':f['sha256'],'file':'r'}]}
    result=evaluate(snap,{'identity_verified':True,'context_verified':True,'gallery_complete':False,'images':[]},read=lambda _:raw)
    assert result['reuse']['status']=='unverified' and result['coverage']=='partial'
    budget=compare_references([image],[{'id':'r','name':'source','file':'r','features':f}],lambda _:raw,budget=0)
    assert budget['coverage']=='partial'


def test_image_analysis_failure_preserves_valid_price(monkeypatch):
    import app.monitor_engine as module
    raw=png();f=features(raw)
    def broken(*_args,**_kwargs): raise ValueError('invalid image evidence')
    monkeypatch.setattr(module,'compare_references',broken)
    result=evaluate({'references':[{'id':'r','name':'source','digest':f['sha256'],'file':'r'}]},
        {'identity_verified':True,'context_verified':True,'gallery_complete':True,'raw_price':'$12.99','currency':'USD',
        'shipping_fee':{'status':'free','cents':0},
        'images':[{'file':'i','features':f}]},read=lambda _:raw)
    assert result['price']['observed_cents']==1299
    assert result['reuse']['status']=='unverified' and result['coverage']=='partial'


def test_different_sellers_do_not_compare_prices(accounts):
    client,_,engine,directory=accounts;target=create(client)
    queue(client,target);process_one(engine,directory,collector(seller='A'))
    queue(client,target);process_one(engine,directory,collector('$119.99',seller='B'))
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['latest']['result']['price']['change_status']=='baseline'


def test_stale_lease_recovery_preserves_attempts_and_config(accounts):
    client,_,engine,directory=accounts;target=create(client)
    job=queue(client,target)
    with Session(engine) as session,session.begin():
        row=session.get(MonitorRun,job['id']);row.status='running';row.lease_until=1
        row.attempts=json.dumps([{'started_at':now(),'status':'running'}])
    response=client.put(BASE+'/targets/'+target['id'],json={**BODY,'postal_code':'90210','revision':target['revision']})
    assert response.status_code==200
    seen=[]
    def check_old(snapshot,destination):
        seen.append(snapshot['postal_code']);return collector()(snapshot,destination)
    assert process_one(engine,directory,check_old)
    assert seen==['10001']
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert len(detail['latest']['attempts'])==2
    assert detail['latest']['status']=='succeeded' and not detail['can_schedule']


def test_origin_guard_and_invalid_evidence(accounts):
    client,_,_,_=accounts
    assert client.post(BASE+'/targets',json=BODY,headers={'Origin':'https://evil.example'}).status_code==403
    target=create(client)
    assert client.get(BASE+'/targets/'+target['id']+'/evidence',params={'key':'../../private'}).status_code==422
    assert client.get(BASE+'/targets/'+target['id']+'/export?status=bad').status_code==422


def test_monitor_migration_roundtrip(tmp_path):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect
    from app.database import Base,make_engine
    url='sqlite:///'+(tmp_path/'migration.sqlite').as_posix()
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.attributes['database_url']=url
    command.upgrade(config,'head')
    engine=make_engine(url)
    for table in ('monitor_targets','monitor_runs','monitor_events','monitor_references','monitor_audits','monitor_mail_preferences','monitor_mail_outbox'):
        assert {c['name'] for c in inspect(engine).get_columns(table)}==set(Base.metadata.tables[table].columns.keys())
    command.downgrade(config,'0036_category_research')
    assert 'monitor_targets' not in inspect(engine).get_table_names()
    command.upgrade(config,'head')
    assert 'monitor_targets' in inspect(engine).get_table_names()
    engine.dispose()


def test_manual_verification_continue_stays_in_same_attempt_and_is_private(accounts):
    client,_,engine,directory=accounts;target=create(client)
    stranger,_=member(accounts,'stranger')
    job=queue(client,target)
    challenge_id=str(uuid4())
    def interactive(snapshot,destination,verification):
        verification('waiting',{'challenge_id':challenge_id,'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat(),'message':'fixture: waiting for human'})
        detail=client.get(BASE+'/targets/'+target['id']).json()
        assert detail['latest']['status']=='waiting_for_verification'
        assert len(detail['latest']['attempts'])==1
        path=BASE+'/runs/'+job['id']+'/verification'
        body={'challenge_id':challenge_id,'action':'continue'}
        assert stranger.post(path,json=body).status_code==404
        assert client.post(path,json={**body,'challenge_id':str(uuid4())}).status_code==409
        assert client.post(path,json=body).status_code==200
        assert client.post(path,json=body).status_code==200  # double click is idempotent
        assert verification('poll')=='continue'
        verification('still_waiting',{'message':'fixture: not yet complete'})
        assert verification('poll')=='wait'
        assert client.post(path,json=body).status_code==200
        verification('resumed')
        assert client.post(path,json=body).status_code==409
        return collector()(snapshot,destination)
    assert process_one(engine,directory,interactive)
    run=client.get(BASE+'/targets/'+target['id']).json()['latest']
    assert run['id']==job['id'] and run['status']=='succeeded'
    assert len(run['attempts'])==1 and run['observation']['verification']['state']=='completed'


def test_manual_verification_cancel_and_expiry_are_not_retried(accounts):
    client,_,engine,directory=accounts;target=create(client);job=queue(client,target)
    def interactive(snapshot,destination,verification):
        challenge_id=str(uuid4())
        verification('waiting',{'challenge_id':challenge_id,'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat(),'message':'fixture'})
        assert client.post(BASE+'/runs/'+job['id']+'/verification',json={'challenge_id':challenge_id,'action':'cancel'}).status_code==200
        assert verification('poll')=='cancel'
        raise CollectionError('用户取消了本次人工验证，未自动重试。')
    assert process_one(engine,directory,interactive)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['latest']['status']=='failed' and len(detail['latest']['attempts'])==1
    assert not process_one(engine,directory,interactive)
    second=queue(client,target)
    with Session(engine) as session,session.begin():
        stale=session.get(MonitorRun,second['id']);stale.status='waiting_for_verification';stale.lease_until=1
        stale.attempts=json.dumps([{'status':'running'}])
    assert not process_one(engine,directory,interactive)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['latest']['status']=='failed' and '过期' in detail['latest']['error']
    assert detail['latest']['attempts'][0]['status']=='failed'


def test_human_gate_waits_for_explicit_confirmation_without_operating_controls(tmp_path):
    from app.monitor_collector import wait_for_human
    class Page:
        waiting=True
        calls=[]
        def locator(self,_): return self
        def inner_text(self,**_): return 'Robot or human?' if self.waiting else 'Product detail'
        def all(self): return []
        def screenshot(self,**_): self.calls.append('screenshot')
        def bring_to_front(self): self.calls.append('front')
        def is_closed(self): return False
        def wait_for_timeout(self,_): self.calls.append('wait')
    page=Page();actions=[]
    def callback(action,detail=None):
        actions.append(action)
        if action=='poll': return 'continue'
        if action=='still_waiting': page.waiting=False  # fixture human completed externally
    wait_for_human(page,tmp_path,callback,enabled=True,seconds=2)
    assert actions==['waiting','poll','still_waiting','poll','resumed']
    assert page.calls==['screenshot','front','wait']
    with pytest.raises(CollectionError,match='可见 Chrome'):
        wait_for_human(page,tmp_path,None,enabled=False)


def test_manual_verification_timeout_and_closed_window(tmp_path):
    from app.monitor_collector import wait_for_human
    class Page:
        def screenshot(self,**_): pass
        def bring_to_front(self): pass
        def is_closed(self): return True
    with pytest.raises(CollectionError,match='窗口已关闭'):
        wait_for_human(Page(),tmp_path,lambda *_:'wait',enabled=True)
    with pytest.raises(CollectionError,match='超过10分钟'):
        wait_for_human(Page(),tmp_path,lambda *_:'wait',enabled=True,seconds=0)


def test_browser_dom_adapters_skip_strikethrough_and_read_identity():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            page.set_content('''<input id="ASIN" value="B012345678"><h1 id="productTitle">Carport</h1>
              <div id="corePrice_feature_div"><span class="a-price a-text-price"><span class="a-offscreen">$200.00</span></span>
              <span class="a-price"><span class="a-offscreen">$100.00</span></span></div>
              <a id="sellerProfileTriggerId" href="https://www.amazon.com/sp?seller=SELLER1">Seller one</a>
              <div id="glow-ingress-line2">New York 10001</div><div id="deliveryBlockMessage">Delivery tomorrow</div>''')
            value=read_product(page,'amazon')
            assert value['raw_price']=='$100.00' and value['seller_id']=='SELLER1' and value['shipping_verified']
            page.set_content('''<link rel="canonical" href="https://www.walmart.com/ip/123456789"><main><h1>Carport</h1>
              <meta itemprop="price" content="129.00"><meta itemprop="priceCurrency" content="USD">
              <span data-testid="seller-name">Walmart.com</span><span data-testid="fulfillment-address">10001</span>
              <button data-testid="fulfillment-shipping" aria-checked="true">Shipping</button></main>''')
            value=read_product(page,'walmart')
            assert value['raw_price']=='129.00' and value['currency']=='USD'
            assert value['seller_id']=='WALMART_RETAIL' and value['shipping_verified']
        finally: browser.close()


def test_embedded_current_product_excludes_recommendations_and_wrong_identity():
    from app.monitor_collector import embedded_product
    product={'usItemId':'123','priceInfo':{'currentPrice':{'price':249.96,'currencyUnit':'USD'}},
             'imageInfo':{'allImages':[{'url':'https://i5.walmartimages.com/seo/one.jpeg'},
                                       {'url':'https://i5.walmartimages.com/seo/two.jpeg'}]}}
    document={'props':{'pageProps':{'initialData':{'data':{'product':product,
        'recommendations':[{'usItemId':'456','priceInfo':{'currentPrice':{'price':1}}}]}}}}}
    value=embedded_product([document],'walmart','123')
    assert value['price']=='249.96' and value['currency']=='USD'
    assert len(value['images'])==2 and value['gallery_complete']
    assert not embedded_product([document],'walmart','456')['images']
    product['imageInfo']['allImages'].append({'url':'http://127.0.0.1/private'})
    assert not embedded_product([document],'walmart','123')['gallery_complete']
    assert embedded_product([{'props':None}],'walmart','123')['images']==[]


def test_json_ld_does_not_assume_complete_gallery_or_lowest_offer():
    from app.monitor_collector import embedded_product
    document={'@graph':[{'@type':'Product','url':'https://www.amazon.com/dp/B012345678',
        'offers':{'@type':'AggregateOffer','lowPrice':1,'highPrice':999,'priceCurrency':'USD'},
        'image':['https://m.media-amazon.com/images/I/current.jpg']},
        {'@type':'Product','sku':'B099999999','offers':{'price':1},'image':'https://m.media-amazon.com/images/I/other.jpg'}]}
    value=embedded_product([document],'amazon','B012345678')
    assert not value['price'] and not value['gallery_complete']
    assert value['images']==['https://m.media-amazon.com/images/I/current.jpg']


def test_images_can_be_verified_without_shipping_but_price_cannot():
    value={'identity_verified':True,'context_verified':False,'gallery_complete':True,
           'raw_price':'$249.96','currency':'USD','seller_id':'SELLER','images':[]}
    result=evaluate({'references':[]},value)
    assert result['images']['status']=='baseline'
    assert result['price']['status']=='unverified' and result['coverage']=='partial'


def test_unverified_display_price_remains_visible_without_price_alerts(accounts):
    client,_,engine,directory=accounts
    target=create(client,required_price='300.00');queue(client,target)
    def reading(snapshot,destination):
        value=collector('$249.96')(snapshot,destination)
        value['context_verified']=False
        return value
    assert process_one(engine,directory,reading)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    price=detail['latest']['result']['price']
    assert price['captured_cents']==24996 and price['observed_cents'] is None
    assert detail['latest']['result']['images']['status']=='baseline'
    assert not any(event['kind'] in ('price_change','price_deviation') for event in detail['events'])


def test_embedded_data_dom_integration_and_empty_currency():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            data={'props':{'pageProps':{'initialData':{'data':{'product':{
                'usItemId':'123','priceInfo':{'currentPrice':{'price':99,'currencyUnit':'USD'}},
                'imageInfo':{'allImages':[{'url':'https://i5.walmartimages.com/seo/one.jpeg'},
                                          {'url':'https://i5.walmartimages.com/seo/two.jpeg'}]}}}}}}}
            page.set_content('<link rel="canonical" href="https://www.walmart.com/ip/123">'
                '<h1>Current product</h1><meta itemprop="priceCurrency" content="">'
                '<span itemprop="price">Now $249.96</span>'
                '<script id="__NEXT_DATA__" type="application/json">'+json.dumps(data)+'</script>')
            value=read_product(page,'walmart')
            assert value['raw_price']=='Now $249.96' and value['currency']=='USD'
            assert len(value['structured']['images'])==2 and value['structured']['gallery_complete']
            page.set_content('<input id="ASIN" value="B012345678"><h1 id="productTitle">Current</h1>'
                '<img id="landingImage" src="https://m.media-amazon.com/images/I/current.jpg">'
                '<div id="imageBlock"><script>var data={"colorImages":{"initial":'
                '[{"hiRes":"https://m.media-amazon.com/images/I/current.jpg"},'
                '{"hiRes":"https://m.media-amazon.com/images/I/detail.jpg"}]}};</script></div>')
            value=read_product(page,'amazon')
            assert len(value['structured']['images'])==2 and value['structured']['gallery_complete']
            page.locator('#landingImage').evaluate('(e)=>e.src="https://m.media-amazon.com/images/I/other-variant.jpg"')
            assert not read_product(page,'amazon')['structured']['gallery_complete']
        finally: browser.close()


@pytest.mark.parametrize('text,expected',[
    ('Shipping fee $80.00',8000),('$5.99 delivery December 12',599),
    ('FREE Shipping',0),('FREE delivery Tomorrow',0),('Shipping $0.00',0),
    ('Free pickup',None),('Shipping calculated at checkout',None),
    ('FREE shipping on orders over $35',None),('FREE delivery for Prime members',None),
    ('Shipping fee $1.999',None),('Shipping fee $5.00 - $10.00',None),
    ('Shipping fee $80.00 Free shipping',None),('',None),
])
def test_shipping_fee_parser_distinguishes_free_unknown_and_conditional(text,expected):
    from app.monitor_prices import shipping_fee
    assert shipping_fee(text)['cents']==expected


def test_total_price_includes_shipping_and_retains_comparison_scope():
    from app.monitor_prices import PRICE_BASIS
    snapshot={'required_price':'300.00','tolerance_cents':0,'references':[]}
    observation={'identity_verified':True,'context_verified':True,'raw_price':'$249.96','currency':'USD',
                 'gallery_complete':True,'images':[],'shipping_fee':{'status':'paid','cents':8000}}
    result=evaluate(snapshot,observation)
    price=result['price']
    assert price['item_cents']==24996 and price['shipping_cents']==8000
    assert price['observed_cents']==32996 and price['difference_cents']==2996
    assert price['status']=='above_required' and price['basis']==PRICE_BASIS
    previous={'id':'old','result':{'price':{'observed_cents':24996}}}
    assert evaluate(snapshot,observation,previous_price=previous)['price']['change_status']=='baseline'
    observation['shipping_fee']={'status':'free','cents':0}
    free=evaluate(snapshot,observation,previous_price={'id':'paid','result':result})['price']
    assert free['observed_cents']==24996 and free['change_cents']==-8000
    assert free['status']=='below_required'
    assert evaluate({**snapshot,'required_price':'249.96'},observation)['price']['status']=='match'
    assert evaluate({**snapshot,'required_price':'250.00','tolerance_cents':4},observation)['price']['status']=='within_tolerance'
    observation['shipping_fee']={'status':'unknown','cents':None}
    unknown=evaluate(snapshot,observation)['price']
    assert unknown['observed_cents'] is None and unknown['total_cents'] is None
    assert unknown['item_cents']==24996 and unknown['status']=='unverified'


def test_total_price_alert_and_export_include_shipping(accounts):
    client,_,engine,directory=accounts;target=create(client,required_price='300.00');queue(client,target)
    def paid(snapshot,destination):
        value=collector('$249.96')(snapshot,destination)
        value['shipping_fee']={'status':'paid','cents':8000,'raw_text':'Shipping fee $80.00'}
        return value
    process_one(engine,directory,paid)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    events=[event for event in detail['events'] if event['kind']=='price_deviation']
    assert len(events)==1 and '$329.96' in events[0]['summary'] and '$80.00' in events[0]['summary']
    rows=list(load_workbook(io.BytesIO(client.get(BASE+'/targets/'+target['id']+'/export').content))['检查明细'].values)
    assert rows[1][10]==329.96 and rows[1][18:21]==(249.96,80,329.96)
    queue(client,target)
    def unverified(snapshot,destination):
        value=paid(snapshot,destination);value['context_verified']=False;return value
    process_one(engine,directory,unverified)
    detail=client.get(BASE+'/targets/'+target['id']).json()
    assert detail['latest']['result']['price']['observed_cents'] is None
    assert detail['latest']['result']['price']['provisional_difference_cents']==2996
    assert any(event['kind']=='price_deviation_unverified' for event in detail['events'])


def test_shipping_dom_is_limited_to_current_offer():
    from app.monitor_prices import read_shipping
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            page.set_content('<main><section><h2>How you’ll get this item:</h2><div>Shipping fee $80.00</div></section>'
                '<section>Recommendations: FREE shipping</section></main>')
            assert read_shipping(page,'walmart')['cents']==8000
            page.set_content('<div id="deliveryBlockMessage">FREE delivery Tomorrow</div>'
                             '<section>Recommendations: $50 shipping</section>')
            assert read_shipping(page,'amazon')['cents']==0
            page.set_content('<section>Recommendations: FREE shipping</section>')
            assert read_shipping(page,'amazon')['cents'] is None
        finally: browser.close()
