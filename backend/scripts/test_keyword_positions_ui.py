"""Desktop acceptance with synthetic MCP snapshots; no provider requests."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.cache' / 'category-browser-tools'))
from playwright.sync_api import sync_playwright


def main():
    calls, errors = [], []
    observed = '2026-12-08T15:09:30-08:00'
    positions = [
        {'type': 'or', 'page': 3, 'index': 42, 'rank': 138, 'observed_at': observed},
        {'type': 'sp', 'page': 1, 'index': 6, 'rank': 6, 'observed_at': observed},
        {'type': 'sor', 'page': 2, 'index': None, 'rank': None, 'observed_at': observed},
        {'type': 'sb', 'page': 1, 'index': 2, 'rank': None, 'observed_at': None},
    ]
    row = {'keyword': 'carport', 'natural_rank': 138, 'ad_rank': 6, 'search_volume': None,
           'traffic_share': .414894, 'traffic_types': ['ORGANIC', 'ADS'], 'updated_at': None,
           'ad_rank_at': observed, 'positions': positions, 'natural_rank_at': observed}
    base = {'id': 'new', 'provider': 'xiyou', 'owner_id': 'test', 'author': '测试成员',
        'shared': True, 'can_edit': True, 'created_at': '2026-12-09T15:00:00Z',
        'asin': 'B012345678', 'marketplace': 'US', 'data_range': 'LAST_7_DAYS', 'month': '',
        'traffic_type': 'ALL', 'status': 'succeeded', 'loaded_count': 1, 'loaded_pages': 1,
        'next_cursor': None, 'truncated': False, 'data_month': None, 'source_time': None,
        'period_start': None, 'period_end': None, 'summary': {'keywordCount': 1}, 'error': '',
        'items': [row], 'pages': [{'id': 'page', 'cursor': 0, 'status': 'succeeded', 'error': '',
            'created_at': '2026-12-09T15:00:00Z', 'updated_at': '2026-12-09T15:00:01Z',
            'cost_credits': 1, 'billing': None, 'source_time': None}]}
    legacy = copy.deepcopy(base)
    legacy.update(id='legacy', provider='sellersprite', data_range='LAST_30_DAYS')
    legacy['items'][0].update(natural_rank=49, positions=[], natural_rank_at=None)
    before = copy.deepcopy(base)
    before['id'] = 'before'
    records = {'new': base, 'before': before, 'legacy': legacy}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel='chrome')
        try:
            page = browser.new_page(viewport={'width': 1600, 'height': 1100}, reduced_motion='reduce')
            page.on('pageerror', lambda e: errors.append(str(e)))
            def mock(route):
                request = route.request
                path = request.url.split('/api/', 1)[1].split('?', 1)[0]
                if path == 'auth/me':
                    value = {'user': {'id': 'test', 'username': 'tester', 'display_name': '测试成员',
                        'role': 'admin', 'is_active': True, 'must_change_password': False}, 'setup_required': False}
                elif path == 'keyword-rankings/services': value = {'configured': True, 'xiyou_configured': True}
                elif path == 'keyword-rankings/snapshots': value = {'items': list(records.values()), 'has_more': False}
                elif path.endswith('/trends'): value = {'items': []}
                elif path == 'keyword-rankings/queries':
                    calls.append(request.post_data_json)
                    value = base | {'cache_hit': False}
                elif path.endswith('/export'):
                    return route.fulfill(status=200, content_type='text/csv', body='关键词,位置\ncarport,P3-42')
                elif '/compare/' in path:
                    value = {'provider': 'xiyou', 'current_id': 'new', 'baseline_id': 'before', 'note': '合成数据对比',
                        'items': [{'keyword': 'carport', 'observation': 'both', 'positions_before': positions,
                            'positions_after': positions, 'natural_rank_change': 0, 'ad_rank_change': 0}]}
                else:
                    key = path.split('/')[-1]
                    if key not in records: raise AssertionError('Unexpected request: ' + path)
                    value = records[key]
                route.fulfill(status=200, content_type='application/json', body=json.dumps(value))
            page.route('**/api/**', mock)
            page.goto((sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:5196') + '/#/keywords?snapshot=new')
            page.wait_for_load_state('networkidle')
            page.get_by_role('heading', name='关键词与位置', exact=True).wait_for()
            # Inspect the rendered table before exercising its controls.
            table = page.locator('.kr-table')
            assert 'carport' in table.inner_text()
            assert 'OR · P3-42' in table.inner_text() and 'SP · P1-6' in table.inner_text()
            assert 'SOR · 第2页 · 页内位置未提供' in table.inner_text()
            assert 'SB · P1-2' in table.inner_text()
            assert '北京时间' in table.inner_text() and '采集时间：未提供' in table.inner_text()
            assert '近7天' in page.locator('.mi-metrics').inner_text()
            assert page.get_by_label('位置换算每页结果数').count() == 0
            assert page.get_by_label('选择对照记录').locator('option[value="legacy"]').count() == 0
            page.get_by_label('选择对照记录').select_option('before')
            page.get_by_role('button', name='比较已加载数据').click()
            page.get_by_text('合成数据对比', exact=True).wait_for()
            assert page.get_by_text('OR · P3-42', exact=True).count() == 3
            page.get_by_role('checkbox', name='同意本次查询及手动翻页', exact=False).check()
            page.get_by_role('button', name='查询关键词', exact=False).click()
            page.get_by_role('status').filter(has_text='查询已提交后台').wait_for()
            assert len(calls) == 1 and calls[0]['provider'] == 'xiyou' and calls[0]['data_range'] == 'LAST_7_DAYS'
            page.reload()
            page.wait_for_load_state('networkidle')
            assert len(calls) == 1
            page.get_by_text('本次扣 1 credits', exact=True).wait_for()
            page.screenshot(path=str(ROOT / '.cache' / 'xiyou-keyword-desktop.png'), full_page=True)
            page.goto((sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:5196') + '/#/keywords?snapshot=legacy')
            page.wait_for_load_state('networkidle')
            page.locator('.kr-table').get_by_role('cell').filter(has_text='原始名次 49').wait_for()
            assert 'P2-1' not in page.locator('.kr-table').inner_text()
            assert not errors, errors
            print('PASS: desktop source coordinates, individual times, missing coordinate, ad types, source-isolated comparison, Xiyou submission, no resubmit on reload, legacy history.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
