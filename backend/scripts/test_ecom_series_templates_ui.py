"""Desktop automatic ecom templates and per-shot overrides; synthetic API only."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.cache' / 'category-browser-tools'))
from playwright.sync_api import sync_playwright


def main():
    requests, errors = [], []
    templates = [
        {'id': '02-lifestyle-scene', 'name': '生活场景', 'variants': [{'id': 'outdoor', 'description': '户外'}]},
        {'id': '04-detail-macro', 'name': '细节特写', 'variants': [{'id': 'texture', 'description': '纹理'}]},
        {'id': '17-exploded-view', 'name': '拆解视图', 'variants': []},
    ]
    workflow = {'id': 'ecom-details-image', 'name': 'ecom · 商品视觉', 'description': '逐张设计',
        'steps': ['明确目的', '逐张选择', '确认设计'], 'templates': templates,
        'defaults': {'scope': 'series', 'template': 'auto', 'variant': '', 'driver': 'visual',
            'output': 'listing', 'campaign': ''}}
    shots = [{'id': key, 'name': name, 'objective': '说明购买理由', 'selling_point': '真实产品功能',
        'content': '展示真实产品', 'layout': '依据本张目的设计', 'copy': '', 'notes': '',
        'size': '2000x2000', 'reference_ids': [], 'ecom_template': {'template': template,
        'variant': variant, 'source': 'auto', 'reason': reason, 'needs_design': False}}
        for key, name, template, variant, reason in [
            ('hero', '产品场景主图', '02-lifestyle-scene', 'outdoor', '整体场景帮助理解产品用途。'),
            ('material', '材质特写', '04-detail-macro', 'texture', '近景纹理更适合证明材质。')]]
    plan = {'id': 'series', 'title': '逐张模板测试', 'kind': 'plan', 'revision': 1, 'stage': 'brief',
        'source_product_id': 'product', 'source': {'product_id': 'product', 'title': '测试产品'},
        'can_edit': True, 'busy': False, 'created_at': '2026-12-16T10:00:00Z', 'updated_at': '2026-12-16T10:00:00Z',
        'settings': {'goal': '场景与材质', 'style': '', 'image_count': 2, 'planning_model': 'planner',
            'learning': {'enabled': False}},
        'skill': {'mode': 'isolated', 'workflow': workflow['id'], 'allow_auto': False, 'options': workflow['defaults']},
        'documents': {'analysis': {'id': 'a', 'confirmed_at': 'now', 'content': {}},
            'brief': {'id': 'brief-1', 'version': 1, 'confirmed_at': None,
                'content': {'shots': shots, 'planning_summary': '每张图有独立职责。', 'art_direction': '统一字体与修图质感。'}},
            'prompts': None},
        'materials': [], 'images': [], 'batches': [], 'executions': [], 'history': [], 'messages': []}
    original_first = copy.deepcopy(shots[0])
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1500, 'height': 1000}, reduced_motion='reduce')
            page.set_default_timeout(10000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('dialog', lambda dialog: dialog.accept())

            def mock(route):
                req = route.request
                path = req.url.split('/api/', 1)[1].split('?', 1)[0]
                if path in ('auth/me', 'auth/session'):
                    value = {'user': {'id': 'tester', 'username': 'tester', 'role': 'admin',
                        'display_name': '测试账号', 'must_change_password': False}, 'setup_required': False}
                elif path == 'image-configs':
                    value = {'model_names': ['planner'], 'planning_model_name': 'planner', 'has_api_key': True,
                        'model_settings': {}, 'request_parameters': {}, 'capabilities': {}}
                elif path == 'creation-projects/workflows':
                    value = [workflow]
                elif path == 'creation-projects/visual-styles':
                    value = {'version': 'test', 'presets': []}
                elif path in ('creation-projects/templates', 'skills', 'skill-packages'):
                    value = []
                elif path == 'creation-projects':
                    value = []
                elif path == 'creation-projects/series':
                    value = plan
                elif path == 'creation-projects/series/documents/brief' and req.method == 'PUT':
                    body = req.post_data_json
                    requests.append(('save', copy.deepcopy(body)))
                    plan['documents']['brief'] = {'id': 'brief-2', 'version': 2,
                        'confirmed_at': None, 'content': body['content']}
                    plan['revision'] += 1
                    value = plan
                elif path == 'creation-projects/series/stages/brief':
                    body = req.post_data_json
                    requests.append(('apply', body))
                    assert body['revision'] == plan['revision']
                    assert body['brief_mode'] == 'optimize'
                    updated = copy.deepcopy(plan['documents']['brief']['content'])
                    updated['shots'][1]['ecom_template'].update(needs_design=False, reason='按手动模板完善拆解视图。')
                    updated['shots'][1]['layout'] = '真实部件沿连接关系分层展示。'
                    plan['documents']['brief'] = {'id': 'brief-3', 'version': 3, 'confirmed_at': None, 'content': updated}
                    plan['revision'] += 1
                    value = plan
                else:
                    raise AssertionError('Unexpected API: ' + path)
                route.fulfill(status=200, content_type='application/json', body=json.dumps(value))

            page.route('**/api/**', mock)
            page.goto(sys.argv[1] + '/#/planning?new=1')
            page.wait_for_load_state('networkidle')
            page.get_by_role('radio', name='ecom · 商品视觉').click()
            assert page.get_by_label('模板选择方式').input_value() == 'auto'
            assert page.get_by_label('默认模板变体').is_disabled()
            page.get_by_label('模板选择方式').select_option('02-lifestyle-scene')
            assert page.get_by_label('默认模板变体').is_enabled()
            page.get_by_label('默认模板变体').select_option('outdoor')
            page.get_by_label('模板选择方式').select_option('auto')
            assert page.get_by_label('默认模板变体').input_value() == ''
            page.goto(sys.argv[1] + '/#/planning?project=series&stage=brief')
            page.wait_for_load_state('networkidle')
            panel = page.get_by_role('region', name='逐张模板与风格')
            panel.locator('details').nth(1).locator('summary').click()
            panel.get_by_label('材质特写的模板', exact=True).select_option('17-exploded-view')
            confirm = page.get_by_role('button', name='确认图需并进入提示词', exact=True)
            assert confirm.is_disabled()
            panel.get_by_role('button', name='应用模板并更新设计').click()
            panel.get_by_text('按手动模板完善拆解视图。', exact=True).wait_for(state='attached')
            assert confirm.is_enabled()
            assert requests[0][0] == 'save' and requests[1][0] == 'apply'
            saved = requests[0][1]['content']['shots']
            assert saved[0] == original_first
            assert saved[1]['ecom_template']['source'] == 'manual'
            assert saved[1]['ecom_template']['template'] == '17-exploded-view'
            assert saved[1]['ecom_template']['needs_design']
            assert plan['documents']['brief']['content']['shots'][0] == original_first
            panel.locator('details').nth(1).evaluate('(element)=>element.open=true')
            panel.scroll_into_view_if_needed()
            page.screenshot(path=str(ROOT / '.cache' / 'ecom-series-templates.png'))
            assert not errors, errors
            print('PASS: automatic creation defaults, variant reset, per-shot override, saved revision, design refresh and confirmation guard; no paid calls')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
