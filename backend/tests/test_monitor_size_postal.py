import json
import time
from datetime import datetime, timedelta, timezone

from test_monitor_collector_v5 import page, A, B, P
from app.monitor_collector import _location
from app.monitor_signals import read_size_options, evaluate_variations
from test_auth import accounts


def test_size_controls_not_recommendations_and_unavailable_still_present(page):
    page.set_content(f'<input id="ASIN" value="{A}"><div id="inline-twister-row-size_name"><ul>'
        f'<li data-asin="{A}" class="swatchSelect" title="Click to select 12x20">12x20</li>'
        f'<li data-asin="{B}" class="swatchUnavailable" title="10x15">10x15</li></ul></div>'
        '<div id="recommendations"><li data-asin="B099999999">20x30</li></div>')
    options = read_size_options(page, A)
    assert options['asins'] == [A, B] and options['complete']
    assert options['options'][1]['available'] is False
    result = evaluate_variations({'monitor_variations': True, 'expected_children': [A, B]},
        {'identity_verified': True, 'variation_options': options})
    assert result['status'] == 'intact' and result['method'] == 'visible-size-options-v1'


def test_missing_size_requires_same_independent_repeat():
    snap = {'monitor_variations': True, 'expected_children': [A, B]}
    current = {'identity_verified': True, 'variation_options': {'verified': True, 'complete': True,
        'asins': [A], 'options': [{'asin': A, 'label': '12x20'}]}}
    first = evaluate_variations(snap, current, {'status': 'split', 'parents': {A: P}})
    assert first['status'] == 'suspected_split' and first['missing'] == [B]
    assert evaluate_variations(snap, current, first)['status'] == 'split'
    current['delivery_context'] = {'status': 'unverified'}
    assert evaluate_variations(snap, current, first)['status'] == 'unverified'
    del current['delivery_context']
    current['variation_options']['complete'] = False
    assert evaluate_variations(snap, current, first)['status'] == 'unverified'


def test_collapsed_options_do_not_prove_missing_size(page):
    page.set_content(f'<input id="ASIN" value="{A}"><div id="variation_size_name"><ul>'
        f'<li data-asin="{A}">12x20</li><li data-asin="{B}" style="display:none">10x15</li></ul>'
        '<button>See all sizes</button></div>')
    options = read_size_options(page, A)
    assert not options['complete']
    assert evaluate_variations({'monitor_variations': True, 'expected_children': [A, B]},
        {'identity_verified': True, 'variation_options': options})['status'] == 'unverified'


def test_options_without_asin_do_not_prove_missing_size(page):
    page.set_content(f'<input id="ASIN" value="{A}"><div id="variation_size_name"><ul>'
        f'<li data-asin="{A}">12x20</li><li>10x15</li></ul></div>')
    options = read_size_options(page, A)
    result = evaluate_variations({'monitor_variations': True, 'expected_children': [A, B]},
        {'identity_verified': True, 'variation_options': options})
    assert result['status'] == 'unverified' and 'ASIN' in result['reason']


def test_postal_already_correct(page):
    page.set_content('<span id="glow-ingress-line2">New York 10001</span>')
    assert _location(page, 'amazon', '10001')['status'] == 'verified'


def postal_page(country_has_us):
    country = ('<select id="GLUXCountryList" onchange="document.querySelector(\'#zip\').hidden=false">'
        '<option value="DE">Germany</option><option value="US">United States</option></select>') if country_has_us else (
        '<select id="GLUXCountryList"><option value="Choose">Choose</option><option value="DE">Germany</option></select>')
    return '''<div hidden><input id="GLUXConfirmClose"></div><button id="nav-global-location-popover-link" onclick="document.querySelector('#dialog').hidden=false">Address</button>
        <span id="glow-ingress-line2">Germany</span><div id="dialog" hidden>'''+country+f'''
        <div id="zip" {'hidden' if country_has_us else ''}><input id="GLUXZipUpdateInput">
        <span id="GLUXZipUpdate"><button onclick="setTimeout(()=>{{sessionStorage.setItem('zip',document.querySelector('#GLUXZipUpdateInput').value);document.querySelector('#dialog #GLUXConfirmClose').hidden=false}},350)">Apply</button></span></div>
        <button id="GLUXConfirmClose" hidden onclick="document.querySelector('#glow-ingress-line2').textContent='New York '+sessionStorage.getItem('zip');document.querySelector('#dialog').hidden=true">Done</button></div>
        <script>if(sessionStorage.getItem('zip'))document.querySelector('#glow-ingress-line2').textContent='New York '+sessionStorage.getItem('zip')</script>'''


def test_postal_save_completes_before_reload_without_us_in_country_list(page):
    page.route('https://www.amazon.com/dp/'+A, lambda route: route.fulfill(body=postal_page(False)))
    page.goto('https://www.amazon.com/dp/'+A)
    result = _location(page, 'amazon', '10001')
    assert result['status'] == 'verified' and result['before'] == 'Germany'
    assert '10001' in result['actual_text']
    assert page.evaluate('sessionStorage.getItem("zip")') == '10001'


def test_postal_selects_us_when_required(page):
    page.route('https://www.amazon.com/dp/'+A, lambda route: route.fulfill(body=postal_page(True)))
    page.goto('https://www.amazon.com/dp/'+A)
    assert _location(page, 'amazon', '10001')['status'] == 'verified'


def test_postal_waits_for_server_when_dialog_ui_does_not_update(page):
    page.route('https://www.amazon.com/portal-migration/hz/glow/address-change', lambda route:
        route.fulfill(json={'isValidAddress':True}, headers={'set-cookie':'testzip=10001; Path=/; Secure'}))
    html = postal_page(False).replace(
        "setTimeout(()=>{sessionStorage.setItem('zip',document.querySelector('#GLUXZipUpdateInput').value);document.querySelector('#dialog #GLUXConfirmClose').hidden=false},350)",
        "fetch('/portal-migration/hz/glow/address-change',{method:'POST'})")
    html += '<script>if(document.cookie.includes("testzip=10001"))document.querySelector("#glow-ingress-line2").textContent="New York 10001"</script>'
    page.route('https://www.amazon.com/dp/'+A, lambda route:route.fulfill(body=html))
    page.goto('https://www.amazon.com/dp/'+A)
    result = _location(page, 'amazon', '10001')
    assert result['status'] == 'verified' and '10001' in result['actual_text']


def test_size_missing_schedules_once_and_records_correct_alert(accounts):
    from test_competitor_monitor import create, queue, collector
    from app.monitor_engine import process_one
    from app.competitor_monitor_models import MonitorRun, MonitorEvent
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    client, _, engine, directory = accounts
    target = create(client, monitor_variations=True, expected_children=[A, B])
    def collect(age):
        def read(snapshot, destination):
            observation = collector()(snapshot, destination)
            observation.update(observed_at=(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat(),
                delivery_context={'status':'verified'}, variation_options={'verified':True,'complete':True,
                    'asins':[A],'options':[{'asin':A,'label':'12x20ft'}]})
            return observation
        return read
    queue(client, target)
    assert process_one(engine, directory, collector=collect(180))
    with Session(engine) as session:
        runs = list(session.scalars(select(MonitorRun).order_by(MonitorRun.created_at)))
        assert len(runs) == 2 and runs[1].trigger == 'verification'
        follow_id = runs[1].id
    assert process_one(engine, directory, collector=collect(0), timestamp=time.time()+121)
    with Session(engine) as session:
        result = json.loads(session.get(MonitorRun, follow_id).result)['variations']
        assert result['status'] == 'split' and result['missing'] == [B]
        assert len(list(session.scalars(select(MonitorRun)))) == 2
        event = session.scalar(select(MonitorEvent).where(MonitorEvent.kind == 'variation_split'))
        assert '尺寸变体缺失' in event.summary
