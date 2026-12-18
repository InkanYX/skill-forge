"""Desktop acceptance with public-data fixtures; no live collection or model calls."""
import copy
import io
import sys
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'.cache'/'category-browser-tools'))
from playwright.sync_api import sync_playwright, expect


def main():
    target_id = '11111111-1111-4111-8111-111111111111'
    job_id = '22222222-2222-4222-8222-222222222222'
    source_url = '/api/competitor-monitor/targets/'+target_id+'/evidence?key=runs/source/image-001.bin'
    candidate_url = '/api/competitor-monitor/discoveries/'+job_id+'/evidence?key=candidate-123-001.bin'
    product_profile = {'title': 'BrandOne 10x20 Metal Carport Steel Roof', 'brand': 'BrandOne',
        'bullets': ['Steel frame and anchored roof', 'Sheltered space for vehicles'],
        'observed_at': '2026-12-14T01:00:00Z', 'enriched': True,
        'images': [{'position': 1, 'preview_url': source_url}]}
    target = {'id': target_id, 'title': '铁皮车棚', 'url': 'https://www.walmart.com/ip/111',
        'platform': 'walmart', 'item_id': '111', 'owner': {'id': 'test', 'username': 'tester', 'name': '测试账号'},
        'can_manage': True, 'revision': 1, 'enabled': False, 'can_schedule': False, 'next_due': None,
        'unread': 0, 'open_events': 0, 'settings': {'sku': 'CARPORT', 'brand': 'BrandOne', 'variant': '',
            'postal_code': '10001', 'seller_id': '', 'required_price': None, 'tolerance_cents': 0, 'daily_time': '09:30',
            'notes': '', 'monitor_rating': False, 'monitor_variations': False, 'expected_children': [], 'expected_parent': ''},
        'latest': None, 'runs': [], 'events': [], 'references': [], 'product_profile': product_profile}
    item = {'item_id': '123', 'title': 'AnotherBrand 12x20 Metal Carport with Steel Roof', 'brand': 'AnotherBrand',
        'url': 'https://www.walmart.com/ip/123', 'image': candidate_url, 'price': '499', 'currency': 'USD',
        'verified_at': '2026-12-14T02:00:00Z', 'status': 'matched', 'already_monitored': False,
        'newly_discovered': True, 'first_seen_at': '2026-12-14T02:00:00Z', 'bullets': ['Anchored steel frame'],
        'reason': '发现完全相同的图片；品牌不同，标题规格存在差异。',
        'similarity': {'level': 'high', 'brand': 'different', 'image_status': 'exact', 'shared_terms': ['carport', 'steel'],
            'spec_difference': True, 'coverage': 'complete', 'warnings': [], 'matches': [{'kind': 'exact',
                'source_preview': source_url, 'candidate_preview': candidate_url, 'source_position': 1, 'candidate_position': 1}]}}
    job = {'id': job_id, 'status': 'succeeded', 'can_manage': True, 'created_at': '2026-12-14T02:00:00Z', 'error': '',
        'result': {'stage': '识别完成', 'pages_scanned': 3, 'source_profile': product_profile, 'items': [item,
            {**item, 'item_id': '456', 'title': 'Unrelated item', 'image': None, 'status': 'unverified', 'verified_at': None,
                'similarity': {'level': 'insufficient', 'brand': 'unknown', 'image_status': 'unverified',
                    'spec_difference': False, 'coverage': 'partial', 'warnings': [], 'matches': []}}]}}
    jobs = [job]; submitted = []; imported = []; errors = []
    stream = io.BytesIO(); image = Image.new('RGB', (360, 360), '#f7f6ed'); draw = ImageDraw.Draw(image)
    draw.polygon([(40, 130), (180, 40), (320, 130)], fill='#425850'); draw.rectangle((45, 130, 55, 320), fill='#7e8983')
    draw.rectangle((305, 130, 315, 320), fill='#7e8983'); image.save(stream, format='JPEG')
    def api(route):
        path = urlsplit(route.request.url).path.removeprefix('/api/')
        if '/evidence' in path:
            route.fulfill(body=stream.getvalue(), content_type='image/jpeg'); return
        if path in ('auth/status', 'auth/me'):
            value = {'auth_enabled': True, 'authenticated': True, 'setup_required': False,
                'user': {'id': 'test', 'username': 'tester', 'display_name': '本地测试', 'role': 'admin', 'must_change_password': False}}
        elif path == 'competitor-monitor/targets': value = [target]
        elif path == 'competitor-monitor/targets/'+target_id: value = target
        elif path == 'competitor-monitor/discoveries': value = jobs if 'source_target_id' in route.request.url else []
        elif path == 'competitor-monitor/discoveries/related':
            submitted.append(route.request.post_data_json); job['status'] = 'waiting_for_verification'
            job['result']['verification'] = {'challenge_id': '33333333-3333-4333-8333-333333333333', 'message': '请在服务器 Chrome 完成人工验证。'}
            value = job
        elif path.endswith('/control'):
            job['status'] = 'succeeded'; job['result'].pop('verification', None); value = job
        elif path.endswith('/import'):
            imported.append(route.request.post_data_json); item['already_monitored'] = True; value = {'created': ['new-target'], 'skipped': []}
        else: value = []
        route.fulfill(json=copy.deepcopy(value))
    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True, channel='msedge', args=['--disable-gpu'])
        try:
            page = browser.new_page(viewport={'width': 1600, 'height': 1100})
            page.on('pageerror', lambda error: errors.append(str(error))); page.route('**/api/**', api)
            page.goto(sys.argv[1]+'/#/monitor'); page.wait_for_load_state('networkidle')
            page.get_by_role('button').filter(has_text='铁皮车棚').click()
            page.get_by_role('button', name='识别相关链接', exact=True).click()
            panel = page.get_by_role('region', name='识别相关链接', exact=True)
            expect(panel.get_by_text('高度相关', exact=True)).to_be_visible()
            expect(panel.get_by_text('品牌不同', exact=True)).to_be_visible()
            expect(panel.get_by_text('规格存在差异', exact=True)).to_be_visible()
            expect(panel.get_by_text('Unrelated item', exact=False)).not_to_be_visible()
            panel.get_by_text('查看图片对比 · 1 组证据', exact=True).click()
            expect(panel.locator('.cm-related-comparison').get_by_alt_text('来源图片 1', exact=True)).to_be_visible()
            expect(panel.locator('.cm-related-comparison').get_by_alt_text('候选图片 1', exact=True)).to_be_visible()
            panel.screenshot(path=str(ROOT/'.cache/monitor-related-desktop.png'))
            panel.get_by_label('结果范围').select_option('all')
            expect(panel.get_by_label('选择相关商品 456', exact=True)).to_be_disabled()
            panel.get_by_label('选择相关商品 123', exact=True).check()
            panel.get_by_role('button', name='加入监控（1）', exact=True).click()
            expect(panel.get_by_label('选择相关商品 123', exact=True)).to_be_disabled()
            assert imported == [{'item_ids': ['123']}]
            panel.get_by_role('button', name='识别相关新链接 ↗', exact=True).click()
            expect(panel.get_by_role('button', name='已完成验证，继续识别', exact=True)).to_be_visible()
            assert submitted == [{'source_target_id': target_id, 'keywords': [], 'max_products': 20, 'max_pages': 1}]
            panel.get_by_role('button', name='已完成验证，继续识别', exact=True).click()
            expect(panel.get_by_role('button', name='已完成验证，继续识别', exact=True)).not_to_be_visible()
            # Team mode can see the results and source, but cannot mutate another user's record.
            target['can_manage'] = False; job['can_manage'] = False
            page.get_by_role('button', name='团队记录', exact=True).click()
            page.get_by_role('button', name='全部账号', exact=False).click()
            page.get_by_role('button').filter(has_text='铁皮车棚').click()
            page.get_by_role('button', name='识别相关链接', exact=True).click()
            expect(panel.get_by_role('button', name='识别相关新链接 ↗', exact=True)).not_to_be_visible()
            expect(panel.get_by_role('button', name='加入监控（0）', exact=True)).not_to_be_visible()
            assert not errors, errors
            print('PASS: source profile, matching evidence, side-by-side images, filtering, import, verification and team read-only; no browser errors.')
        finally: browser.close()


if __name__ == '__main__': main()
