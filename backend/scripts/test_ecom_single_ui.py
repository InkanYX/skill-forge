"""Desktop ecom single flow using synthetic API responses; no paid requests."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.cache' / 'category-browser-tools'))
from playwright.sync_api import sync_playwright


def main():
    created = []
    stages = []
    errors = []
    product = {'id': 'product', 'title': '测试车棚', 'kind': 'product', 'updated_at': '2026-12-16T10:00:00Z'}
    plan = {'id': 'single', 'title': '屋面材质单图', 'kind': 'plan', 'source_product_id': 'product',
        'source': {'product_id': 'product', 'title': '测试车棚'}, 'revision': 1, 'stage': 'brief',
        'created_at': '2026-12-16T10:00:00Z', 'updated_at': '2026-12-16T10:00:00Z',
        'can_edit': True, 'busy': False, 'settings': {'goal': '展示屋面材质', 'style': '', 'image_count': 1,
        'image_model': 'image-test', 'learning': {'enabled': False}},
        'skill': {'mode': 'isolated', 'workflow': 'ecom-details-image', 'allow_auto': False,
            'options': {'scope': 'single', 'purpose': 'material', 'template': '04-detail-macro',
                        'variant': '', 'canvas': '2400x1350'}},
        'documents': {'analysis': {'id': 'analysis', 'confirmed_at': 'now', 'content': {}}, 'brief': None, 'prompts': None},
        'materials': [], 'images': [], 'batches': [], 'executions': [], 'history': [], 'messages': []}
    shot = {'id': 'material', 'name': '屋面材质', 'objective': '说明材质', 'selling_point': '材质',
            'content': '展示屋面近景', 'layout': '左图右文', 'copy': 'Roof Material', 'notes': '',
            'size': '2400x1350', 'reference_ids': []}
    templates = [{'id': x, 'name': name, 'variants': []} for x, name in [
        ('11-infographic', '信息图'), ('04-detail-macro', '细节特写')]]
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
                if path in ('auth/session', 'auth/me'):
                    value = {'user': {'id': 'tester', 'username': 'tester', 'display_name': '测试账号',
                        'role': 'admin', 'must_change_password': False}, 'setup_required': False}
                elif path == 'image-configs':
                    value = {'model_names': ['planner', 'image-test'], 'planning_model_name': 'planner',
                        'image_model_name': 'image-test', 'model_name': 'image-test', 'has_api_key': True,
                        'model_settings': {}, 'request_parameters': {}, 'capabilities': {}}
                elif path == 'creation-projects/workflows':
                    value = [{'id': 'ecom-details-image', 'templates': templates}]
                elif path == 'creation-projects' and req.method == 'POST':
                    body = req.post_data_json
                    created.append(body)
                    plan.update(title=body['title'], skill=body['skill'])
                    plan['settings'].update({k: body[k] for k in ('goal', 'style', 'image_count', 'planning_model')})
                    value = plan
                elif path == 'creation-projects':
                    value = [product] if 'kind=product' in req.url else [plan, {**plan, 'id': 'series',
                        'title': '旧套图记录', 'skill': {'mode': 'isolated', 'workflow': 'ecom-details-image', 'options': {}}}]
                elif path == 'creation-projects/single':
                    value = plan
                elif path.startswith('creation-projects/single/stages/'):
                    stage = path.rsplit('/', 1)[-1]
                    stages.append(stage)
                    content = {'shots': [shot], 'planning_summary': '只围绕材质证明设计本张。',
                        'art_direction': '自然光与清晰纹理，简练排版。'} if stage == 'brief' else {
                        'prompts': [{'shot_id': 'material', 'prompt': 'Show the roof material in natural light. Heading: Roof Material.', 'reference_ids': []}]}
                    plan['documents'][stage] = {'id': stage, 'version': 1, 'confirmed_at': None, 'content': content}
                    plan['revision'] += 1
                    value = plan
                elif path.endswith('/confirm'):
                    stage = path.split('/')[-2]
                    plan['documents'][stage]['confirmed_at'] = 'now'
                    plan['revision'] += 1
                    plan['stage'] = 'prompts' if stage == 'brief' else 'images'
                    value = plan
                else:
                    raise AssertionError('Unexpected API: ' + path)
                route.fulfill(status=201 if req.method == 'POST' and path == 'creation-projects' else 200,
                    content_type='application/json', body=json.dumps(value))

            page.route('**/api/**', mock)
            page.goto(sys.argv[1] + '/#/ecom-single')
            page.wait_for_load_state('networkidle')
            section = page.locator('.ecom-single')
            assert section.get_by_text('旧套图记录', exact=True).count() == 0
            section.get_by_role('link', name='新建单张设计', exact=True).click()
            section.get_by_role('radio', name='材质工艺').click()
            assert section.get_by_label('ecom 设计模板').input_value() == 'auto'
            assert section.get_by_label('模板专属变体').is_disabled()
            section.get_by_label('ecom 设计模板').select_option('04-detail-macro')
            assert section.get_by_label('模板专属变体').is_enabled()
            section.get_by_label('ecom 设计模板').select_option('auto')
            section.get_by_label('设计名称', exact=True).fill('屋面材质单图')
            section.get_by_label('所属产品').select_option('product')
            section.get_by_label('本张画面需求', exact=True).fill('展示屋面材质与接缝，文字简练')
            section.get_by_label('画布尺寸').select_option('2400x1350')
            page.evaluate('window.scrollTo(0, 0)')
            page.screenshot(path=str(ROOT / '.cache' / 'ecom-single-create.png'), full_page=True)
            section.get_by_role('button', name='建立单张设计 →', exact=True).click()
            section.get_by_role('button', name='编写本张设计', exact=True).click()
            section.get_by_text('本张设计思路', exact=True).wait_for()
            section.get_by_role('button', name='确认设计 → 编写提示词', exact=True).click()
            section.get_by_role('button', name='编写本张提示词', exact=True).click()
            section.get_by_label('完整英文作图提示词').wait_for()
            page.evaluate('window.scrollTo(0, 0)')
            page.screenshot(path=str(ROOT / '.cache' / 'ecom-single-prompt.png'), full_page=True)
            section.get_by_role('button', name='确认提示词 → 进入生图', exact=True).click()
            section.get_by_role('button', name='生成所选 1 张图片', exact=True).wait_for()
            assert '#/ecom-single?project=single&stage=images' in page.url
            section.get_by_role('link', name='返回修改策划', exact=True).click()
            section.get_by_text('本张设计思路', exact=True).wait_for()
            assert created[0]['image_count'] == 1
            assert created[0]['skill']['options']['scope'] == 'single'
            assert created[0]['skill']['options']['purpose'] == 'material'
            assert created[0]['skill']['options']['template'] == 'auto'
            assert created[0]['skill']['options']['variant'] == ''
            assert created[0]['skill']['options']['canvas'] == '2400x1350'
            assert stages == ['brief', 'prompts']
            assert not errors, errors
            print('PASS: independent records, purpose/canvas, single brief -> prompt -> production -> return; no paid calls')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
