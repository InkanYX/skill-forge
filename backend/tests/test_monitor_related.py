import io
import json
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from test_auth import accounts, member
from test_monitor_collector_v5 import page
from app.competitor_monitor_models import MonitorDiscovery, MonitorRun, MonitorTarget
from app.monitor_collector import embedded_product
from app.monitor_discovery import discover, process_discovery, read_detail
from app.monitor_images import features
from app.monitor_related import compare_candidate, pair_match, queries, source_profile, text_evidence

BASE = '/api/competitor-monitor/discoveries'
TARGETS = '/api/competitor-monitor/targets'


def picture(size=360, fmt='PNG'):
    data = np.random.default_rng(24).integers(0, 256, (size, size, 3), dtype=np.uint8)
    image = Image.fromarray(data)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 30, 160, 190), fill='#365c43', outline='black', width=8)
    draw.line((30, size-20, size-20, 30), fill='white', width=10)
    output = io.BytesIO(); image.save(output, format=fmt)
    return output.getvalue()


def profile(tmp_path, raw=None):
    raw = raw or picture()
    target_id, run_id = str(uuid4()), str(uuid4())
    key = f'runs/{run_id}/image-001.bin'
    folder = tmp_path/'competitor-monitor'/target_id/key
    folder.parent.mkdir(parents=True, exist_ok=True); folder.write_bytes(raw)
    return {'target_id': target_id, 'run_id': run_id, 'item_id': '111', 'platform': 'walmart',
        'title': 'BrandOne 10x20 Metal Carport Steel Roof', 'brand': 'BrandOne',
        'bullets': ['Steel frame with anchored roof', 'Metal carport for vehicles'],
        'images': [{'file': key, 'features': features(raw), 'position': 1}],
        'gallery_complete': True, 'enriched': True, 'observed_at': '2026-12-14T01:00:00Z'}


def test_profile_only_reads_identified_product_and_preserves_all_features(page):
    data = {'props': {'pageProps': {'initialData': {'data': {'product': {'usItemId': '123',
        'brand': 'Real Brand', 'name': 'Metal carport', 'shortDescription': '<ul>' + ''.join(
            f'<li>Feature {i} &amp; evidence</li>' for i in range(7)) + '</ul>',
        'imageInfo': {'allImages': [{'url': 'https://i5.walmartimages.com/a.jpg'}]}},
        'recommendations': [{'usItemId': '456', 'brand': 'Wrong', 'shortDescription': 'Wrong features'}]}}}}}
    page.set_content('<main><h1>Metal carport</h1></main><link rel="canonical" href="https://www.walmart.com/ip/123">'
        + '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>')
    value = read_detail(page, '123')
    assert value['brand'] == 'Real Brand' and len(value['bullets']) == 7
    assert value['bullets'][0] == 'Feature 0 & evidence'
    assert value['images'] == ['https://i5.walmartimages.com/a.jpg']
    assert not embedded_product([data], 'walmart', '456').get('bullets')
    page.set_content('<main><h1>Fallback</h1><section data-testid="product-highlights"><ul><li>Own feature</li></ul></section>'
        '<section id="recommendations"><li>Wrong feature</li></section></main>'
        '<link rel="canonical" href="https://www.walmart.com/ip/123">')
    assert read_detail(page, '123')['bullets'] == ['Own feature']


def test_same_reencoded_resized_crop_and_blank_images():
    raw = picture()
    original = features(raw)
    assert pair_match(raw, raw, original, original)['kind'] == 'exact'
    with Image.open(io.BytesIO(raw)) as image:
        # Lossless pixel identity across supported encodings.
        output = io.BytesIO(); image.save(output, format='WEBP', lossless=True)
        lossless = output.getvalue()
        assert pair_match(raw, lossless, original, features(lossless)) == {'kind': 'exact', 'method': 'pixels'}
        output = io.BytesIO(); image.resize((540, 540)).save(output, format='JPEG', quality=90)
        resized = output.getvalue()
        assert pair_match(raw, resized, original, features(resized))['kind'] == 'similar'
        output = io.BytesIO(); image.crop((40, 40, 320, 320)).save(output, format='PNG')
        cropped = output.getvalue()
        assert pair_match(raw, cropped, original, features(cropped))['kind'] == 'similar'
    def flat(color):
        stream = io.BytesIO(); Image.new('RGB', (320, 320), color).save(stream, format='PNG'); return stream.getvalue()
    a, b = flat('white'), flat('#eeeeee')
    assert pair_match(a, b, features(a), features(b)) is None


def test_queries_include_nonbrand_and_text_does_not_require_brand(tmp_path):
    source = profile(tmp_path)
    plan = queries(source)
    assert plan[0]['brand'] == 'BrandOne' and any(not q['brand'] for q in plan)
    assert all('brandone' not in q['keyword'].lower() for q in plan if not q['brand'])
    assert len(queries(source, ['metal carport', 'steel shelter'])) == 3
    row = {'title': 'Other 12 x 20 Metal Carport Steel Roof', 'brand': 'Other', 'bullets': source['bullets']}
    evidence = text_evidence(source, row)
    assert evidence['brand'] == 'different' and evidence['spec_difference'] and evidence['text_overlap'] > .4


def test_candidate_persists_exact_evidence_and_missing_source_is_not_no_match(tmp_path):
    raw = picture(); source = profile(tmp_path, raw)
    destination = tmp_path/'monitor-discovery'/str(uuid4()); destination.mkdir(parents=True)
    class Reader:
        calls = []
        def get(self, url, **kwargs): self.calls.append(url); return raw, 'image/png', url
        def close(self): pass
    row = {'item_id': '123', 'title': source['title'], 'brand': 'Other', 'bullets': source['bullets'],
        'images': ['https://i5.walmartimages.com/product.png'], 'gallery_complete': True}
    compare_candidate(source, row, destination, lambda: None, Reader)
    assert row['similarity']['level'] == 'high' and row['similarity']['brand'] == 'different'
    match = row['similarity']['matches'][0]
    assert match['kind'] == 'exact' and (destination/match['candidate_file']).is_file()
    source['images'][0]['file'] = '../missing.bin'
    compare_candidate(source, row, destination, lambda: None, Reader)
    assert row['similarity']['image_status'] == 'unverified'
    assert row['similarity']['coverage'] == 'partial'
    count = len(Reader.calls)
    row['images'] = ['https://127.0.0.1/private']
    compare_candidate(source, row, destination, lambda: None, Reader)
    assert len(Reader.calls) == count and row['similarity']['warnings']


def seed_run(engine, target_id, source, raw_time='2026-12-14T01:00:00Z'):
    with Session(engine) as session, session.begin():
        target = session.get(MonitorTarget, target_id)
        identifier = str(uuid4())
        row = MonitorRun(id=identifier, owner_id=target.owner_id, target_id=target.id,
            request_key=identifier, active_key=None, trigger='manual', business_date='2026-12-14',
            missed_dates='[]', snapshot=json.dumps({**json.loads(target.settings), 'url': target.url}), status='partial', observation=json.dumps({
                **source, 'profile_version': 1, 'identity_verified': True}), result='{}', attempts='[]',
            error='', next_attempt=0, created_at=raw_time, updated_at=raw_time)
        session.add(row)
        return identifier


def test_related_api_history_ownership_import_and_evidence(accounts):
    admin, _, engine, directory = accounts
    alice, _ = member(accounts, 'related-alice'); bob, _ = member(accounts, 'related-bob')
    response = alice.post(TARGETS, json={'title': 'Carport', 'url': 'https://www.walmart.com/ip/111', 'postal_code': '10001'})
    assert response.status_code == 201, response.text
    target_id = response.json()['id']
    assert alice.post(BASE+'/related', json={'source_target_id': target_id}).status_code == 409
    raw = picture(); source = profile(directory, raw)
    # Rewrite the profile path into the actual target's evidence directory.
    source['target_id'] = target_id
    key = source['images'][0]['file']; path = directory/'competitor-monitor'/target_id/key
    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)
    first = seed_run(engine, target_id, source)
    changed = {**source, 'title': 'A completely changed title', 'bullets': ['Changed']}
    seed_run(engine, target_id, changed, '2026-12-14T02:00:00Z')
    assert alice.get(TARGETS+'/'+target_id).json()['product_profile']['title'] == source['title']
    team = bob.get(TARGETS+'/'+target_id+'?scope=team')
    assert team.status_code == 200 and team.json()['product_profile']['title'] == source['title']
    assert bob.post(BASE+'/related', json={'source_target_id': target_id}).status_code == 404
    job = alice.post(BASE+'/related', json={'source_target_id': target_id})
    assert job.status_code == 202, job.text
    job = job.json(); job_path = BASE+'/'+job['id']
    assert job['result']['source_profile']['run_id'] == first
    assert alice.get(BASE).json() == []  # brand discovery history remains separate
    assert len(alice.get(BASE+'?source_target_id='+target_id).json()) == 1
    assert alice.post(BASE+'/related', json={'source_target_id': target_id}).status_code == 409
    for other in (admin, bob):
        assert other.get(job_path).status_code == 404
        assert other.post(job_path+'/import', json={'item_ids': ['123']}).status_code == 404
    def collect(settings, publish, control, destination, browser_profile):
        assert settings['kind'] == 'related' and settings['source_profile']['run_id'] == first
        destination.mkdir(parents=True, exist_ok=True)
        row = {'item_id': '123', 'title': source['title'], 'brand': 'Other', 'url': 'https://www.walmart.com/ip/123',
            'images': ['https://i5.walmartimages.com/a.jpg'], 'gallery_complete': True,
            'verified_at': '2026-12-14T03:00:00Z', 'sources': [], 'bullets': source['bullets']}
        class Reader:
            def get(self, *args, **kwargs): return raw, 'image/png', ''
            def close(self): pass
        compare_candidate(settings['source_profile'], row, destination, lambda: None, Reader)
        state = {'items': [row], 'stage': 'Done'}; publish(state, 'running'); return state, 'succeeded'
    assert process_discovery(engine, directory, collect)
    result = alice.get(job_path).json()['result']; item = result['items'][0]
    assert item['newly_discovered'] and not item['already_monitored']
    preview = item['similarity']['matches'][0]['candidate_preview']
    assert alice.get(preview).status_code == 200 and bob.get(preview).status_code == 404
    assert bob.get(preview+'&scope=team').status_code == 200
    assert alice.get(job_path+'/evidence?key=../deployment.env').status_code == 404
    assert len(bob.get(BASE+'?source_target_id='+target_id+'&scope=team').json()) == 1
    imported = alice.post(job_path+'/import', json={'item_ids': ['123', '123']})
    assert imported.status_code == 200 and len(imported.json()['created']) == 1
    assert alice.post(job_path+'/import', json={'item_ids': ['123']}).json()['skipped'] == ['123']
    target = alice.get(TARGETS+'/'+imported.json()['created'][0]).json()
    assert not target['enabled'] and '相关链接识别' in target['settings']['notes']
    later = alice.post(BASE+'/related', json={'source_target_id': target_id}).json()
    assert process_discovery(engine, directory, collect)
    again = alice.get(BASE+'/'+later['id']).json()['result']['items'][0]
    assert not again['newly_discovered'] and again['first_seen_at'] == job['created_at']


def test_related_collector_searches_official_site_without_requiring_same_brand(tmp_path, page, monkeypatch):
    from app import monitor_discovery
    raw = picture(); source = profile(tmp_path, raw)
    destination = tmp_path/'monitor-discovery'/str(uuid4())
    visits = []
    def route(request):
        url = request.request.url; visits.append(url)
        path = urlsplit(url).path
        if path == '/': html = '<header><form role="search" action="/search"><input name="q" type="search"></form></header>'
        elif path == '/search': html = '''<main><div data-testid="item-stack"><div data-item-id="123"><a href="/ip/123"><span data-automation-id="product-title">Other carport</span></a></div></div><nav><button disabled>Next</button></nav></main>'''
        else:
            data = {'props': {'pageProps': {'initialData': {'data': {'product': {'usItemId': '123', 'brand': 'Other',
                'name': source['title'], 'shortDescription': '<ul><li>Steel frame</li></ul>',
                'imageInfo': {'allImages': [{'url': 'https://i5.walmartimages.com/a.jpg'}]}}}}}}}
            html = '<link rel="canonical" href="https://www.walmart.com/ip/123"><main><h1>'+source['title']+'</h1></main><script id="__NEXT_DATA__">'+json.dumps(data)+'</script>'
        request.fulfill(body=html, content_type='text/html')
    page.route('**/*', route)
    class Network:
        def __init__(self, *args): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def public_info(self): return {}
    @contextmanager
    def browser(*args, **kwargs): yield page
    class Reader:
        def get(self, *args, **kwargs): return raw, 'image/png', ''
        def close(self): pass
    monkeypatch.setattr(monitor_discovery, 'BrowserNetwork', Network)
    monkeypatch.setattr(monitor_discovery, 'open_monitor_browser', browser)
    monkeypatch.setattr('app.category_sources.PublicReader', Reader)
    def forbidden(*args): raise AssertionError('Related links must not require the same brand')
    monkeypatch.setattr(monitor_discovery, 'select_brand_filter', forbidden)
    state, status = discover({'kind': 'related', 'source_profile': source, 'keywords': [],
        'max_pages': 1, 'max_products': 20}, lambda *args: None, lambda: {}, destination, tmp_path)
    assert status == 'succeeded', state
    assert len(state['items']) == 1 and state['items'][0]['similarity']['image_status'] == 'exact'
    assert state['items'][0]['brand'] == 'Other' and state['items'][0]['status'] == 'matched'
    searches = [url for url in visits if urlsplit(url).path == '/search']
    assert len(searches) >= 2 and any('BrandOne' not in url for url in searches)
