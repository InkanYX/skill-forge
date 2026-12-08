"""Desktop browser smoke test against the isolated preview; no external calls."""
import json
import secrets
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.cache' / 'category-browser-tools'))

from playwright.sync_api import sync_playwright
from sqlalchemy import delete
from sqlalchemy.orm import Session
from app.auth import hash_password
from app.database import UserAccount, LoginSession, CreationProject, make_engine
from app.category_research import CategoryStudy, validate_demands, validate_matches, now
from app.category_sources import evidence


def main():
    directory = ROOT / '.cache' / 'category-research-local'
    engine = make_engine('sqlite:///' + (directory / 'research.sqlite').as_posix())
    user_id, study_id, product_id = str(uuid4()), str(uuid4()), str(uuid4())
    username, password = 'ui-' + secrets.token_hex(5), secrets.token_urlsafe(24)
    item = evidence('youtube', 'https://www.youtube.com/watch?v=abcdefghijk',
                    'Assembly is very difficult. Numbered parts would help.', 'UI 测试合成证据', now(), 'video-test', 'comment')
    report = validate_demands({'summary': '以下为界面测试合成数据，不是真实调研结果。', 'limitations': ['合成数据仅验证交互。'],
        'demands': [{'title': '安装易用性', 'kind': 'pain', 'explanation': '测试用户希望通过清晰编号理解配件。',
            'severity': 'high', 'mentions': [{'evidence_id': item['id'], 'quote': 'Assembly is very difficult', 'sentiment': 'negative'}]}]}, [item])
    matches = validate_matches({'summary': '仅测试产品适配展示。', 'matches': [{'demand_id': 'demand-1', 'fit': 'supported',
        'claim': '配件清晰编号', 'product_quote': 'Includes numbered parts.', 'recommendation': '展示配件编号细节，不承诺安装时间。'}]},
        report, 'Includes numbered parts.')
    settings = {'keywords': ['metal carport'], 'market': 'US', 'language': 'en', 'days': 365,
        'sources': ['youtube', 'web'], 'asins': [], 'seed_urls': [], 'video_limit': 3, 'comments_per_video': 30, 'page_limit': 5}
    with Session(engine) as session, session.begin():
        session.add(UserAccount(id=user_id, username=username, display_name='本地界面测试', password_hash=hash_password(password),
            role='admin', is_active=True, must_change_password=False, failed_attempts=0, locked_until=0, created_at=now()))
        session.add(CreationProject(id=product_id, owner_id=user_id, title='UI 测试产品', kind='product',
            content=json.dumps({'goal': 'Includes numbered parts.'}), created_at=now(), updated_at=now()))
        session.add(CategoryStudy(id=study_id, owner_id=user_id, title='UI 测试 · 金属车棚品类', status='ready', action='adapt', error='',
            content=json.dumps({'settings': settings, 'evidence': [item], 'report': report,
                'source_results': {'youtube': {'status': 'succeeded', 'retrieved': 1, 'scope': '合成证据',
                    'discovered': 10, 'attempted': 3, 'succeeded': 1, 'calls': 5, 'scanned_comments': 20, 'filtered_comments': 19},
                    'web': {'status': 'empty', 'retrieved': 0, 'warnings': ['合成来源状态']}},
                'adaptation': {**matches, 'product': {'id': product_id, 'title': 'UI 测试产品', 'revision': 1}}}, ensure_ascii=False),
            created_at=now(), updated_at=now()))
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='chrome')
            page = browser.new_page(viewport={'width': 1500, 'height': 1100}, device_scale_factor=1)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto('http://127.0.0.1:5194/#/category-research')
            page.wait_for_load_state('networkidle')
            # Discover actual labels before interacting with the rendered login form.
            labels = page.locator('label').all_text_contents()
            if not any('账号' in label for label in labels):
                raise RuntimeError('Login account label not found')
            page.get_by_label('账号', exact=True).fill(username)
            page.get_by_label('密码', exact=True).fill(password)
            page.get_by_role('button', name='登录', exact=True).click()
            page.get_by_role('link', name='品类需求调研', exact=True).click()
            page.get_by_role('heading', name='UI 测试 · 金属车棚品类', exact=True).wait_for()
            page.get_by_text('1 条本轮记录 · 查看覆盖和限制', exact=True).click()
            page.get_by_text('发现 10 个候选 · 尝试 3 个 · 有效 1 个', exact=True).wait_for()
            page.get_by_text('未获取有效内容', exact=True).wait_for()
            page.get_by_text('1 条本轮记录 · 查看覆盖和限制', exact=True).click()
            actions = []
            def mock_action(route):
                actions.append(route.request.post_data_json)
                route.fulfill(status=202, content_type='application/json', body='{"queued":true}')
            page.route('**/api/category-research/studies/*/actions', mock_action)
            page.get_by_role('button', name='重新采集 YouTube 评论', exact=True).click()
            page.get_by_role('alertdialog').wait_for()
            page.get_by_role('button', name='取消采集', exact=True).click()
            assert not actions
            page.get_by_role('button', name='重新采集 YouTube 评论', exact=True).click()
            page.get_by_role('button', name='确认重新采集', exact=True).click()
            page.get_by_role('status').filter(has_text='采集已排队').wait_for()
            assert actions[-1]['sources'] == ['youtube'] and actions[-1]['refresh']
            page.get_by_label('调研概览', exact=True).wait_for()
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=str(directory / 'category-collection-desktop.png'), full_page=True)
            page.get_by_role('button', name='品类需求', exact=True).click()
            page.get_by_role('heading', name='安装易用性', exact=True).wait_for()
            page.screenshot(path=str(directory / 'category-demands-desktop.png'), full_page=True)
            page.get_by_text('查看 1 条原文依据', exact=True).click()
            page.get_by_role('button', name='查看来源全文与时间 →').click()
            page.get_by_text(item['text'], exact=True).wait_for()
            page.get_by_role('button', name='产品适配', exact=True).click()
            page.get_by_text('配件清晰编号', exact=False).wait_for()
            page.screenshot(path=str(directory / 'category-adaptation-desktop.png'), full_page=True)
            # Exercise analysis lifecycle without calling any paid model or
            # modifying an existing user's research.
            detail_url = 'http://127.0.0.1:8021/api/category-research/studies/' + study_id
            original = page.request.get(detail_url).json()
            simulated = json.loads(json.dumps(original))
            simulated.update(status='failed', action='analyze', error='分析引用未对应到实际采集原文，未保存结果。')
            simulated['data'].pop('report', None)
            detail_pattern = '**/api/category-research/studies/' + study_id
            page.route(detail_pattern, lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(simulated)))
            page.get_by_role('button', name='品类需求', exact=True).click()
            page.reload()
            panel = page.get_by_role('region', name='品类需求分析', exact=True)
            panel.get_by_text('本次需求分析未完成', exact=True).wait_for()
            assert page.get_by_role('heading', name='先让证据说话', exact=True).count() == 0
            retry = panel.get_by_role('button', name='重试分析品类需求', exact=True)
            assert retry.is_enabled()
            simulated.update(status='queued', error='')
            retry.click()
            panel.get_by_text('分析请求已提交，等待执行', exact=True).wait_for()
            assert actions[-1]['action'] == 'analyze'
            assert panel.get_by_role('button', name='分析排队中…', exact=True).is_disabled()
            simulated['status'] = 'running'
            page.reload()
            panel.get_by_text('正在归纳需求并核对原文引用', exact=True).wait_for()
            assert panel.get_by_role('button', name='正在分析…', exact=True).is_disabled()
            assert page.get_by_role('heading', name='先让证据说话', exact=True).count() == 0
            simulated.update(status='failed', error='分析引用未对应到实际采集原文，未保存结果。')
            simulated['data']['report'] = original['data']['report']
            page.reload()
            panel.get_by_text('本次需求分析未完成', exact=True).wait_for()
            page.get_by_role('heading', name='安装易用性', exact=True).wait_for()
            page.screenshot(path=str(directory / 'category-analysis-failed-desktop.png'), full_page=True)
            page.unroute(detail_pattern)
            page.reload()
            page.get_by_role('heading', name='安装易用性', exact=True).wait_for()
            page.get_by_role('button', name='团队调研', exact=True).click()
            shared_panel = page.get_by_role('region', name='团队调研详情', exact=True)
            shared_panel.get_by_role('heading', name='UI 测试 · 金属车棚品类', exact=True).wait_for()
            page.reload()
            shared_panel.get_by_role('button', name='复制到我的调研', exact=True).wait_for()
            assert page.get_by_role('button', name='删除调研', exact=True).count() == 0
            assert page.get_by_role('button', name='分析品类需求', exact=True).count() == 0
            page.screenshot(path=str(directory / 'category-team-desktop.png'), full_page=True)
            shared_panel.get_by_role('button', name='复制到我的调研', exact=True).click()
            page.get_by_role('heading', name='UI 测试 · 金属车棚品类（副本）', exact=True).wait_for()
            page.get_by_role('heading', name='安装易用性', exact=True).wait_for()
            assert page.get_by_role('button', name='我的调研', exact=True).get_attribute('aria-pressed') == 'true'
            page.get_by_role('button', name='删除调研', exact=True).wait_for()
            page.get_by_role('button', name='＋ 新建品类调研', exact=True).click()
            page.get_by_label('调研名称', exact=True).fill('UI 测试 · 新建调研')
            page.get_by_label('品类关键词', exact=True).fill('metal carport, steel shelter')
            page.get_by_text('补充来源与采集范围', exact=True).click()
            assert page.get_by_label('有效视频目标', exact=True).input_value() == '8'
            assert page.get_by_label('每视频评论上限', exact=True).input_value() == '100'
            assert page.get_by_label('有效网页目标', exact=True).input_value() == '10'
            page.get_by_label('有效视频目标', exact=True).fill('6')
            page.get_by_role('button', name='建立调研档案', exact=True).click()
            page.get_by_role('heading', name='UI 测试 · 新建调研', exact=True).wait_for()
            page.get_by_text('采集目标：6 个视频 × 每个最多 100 条评论；每个网页或社媒来源最多 10 篇。实际数量取决于相关内容和访问情况。', exact=True).wait_for()
            page.get_by_role('button', name='开始采集', exact=True).wait_for()
            page.get_by_role('button', name='品类需求', exact=True).click()
            assert page.get_by_role('button', name='分析品类需求', exact=True).is_disabled()
            page.get_by_role('button', name='产品适配', exact=True).click()
            page.get_by_role('button', name='前往品类需求', exact=True).wait_for()
            page.get_by_role('button', name='采集设置', exact=True).click()
            assert page.get_by_role('checkbox', name='Facebook', exact=False).is_checked()
            assert page.get_by_role('checkbox', name='Instagram', exact=False).is_checked()
            page.get_by_label('公开帖文或论坛链接', exact=True).fill('https://www.reddit.com/r/test/comments/abc/carport/')
            page.get_by_role('button', name='保存采集范围', exact=True).click()
            page.get_by_role('status').filter(has_text='采集范围已保存').wait_for()
            page.locator('[data-source="reddit"]').get_by_role('button', name='补录原文', exact=True).click()
            page.get_by_label('原始来源链接', exact=True).fill('https://www.reddit.com/r/test/comments/ui/carport/')
            page.get_by_label('原文标题', exact=True).fill('Carport owner feedback · UI test')
            imported_text = 'The carport assembly instructions were difficult to follow. Numbered parts would make setup much easier.'
            page.get_by_label('公开原文', exact=True).fill(imported_text)
            page.get_by_role('button', name='保存原文证据', exact=True).click()
            page.get_by_text('人工补录 · 未独立核验', exact=True).wait_for()
            page.get_by_text(imported_text, exact=True).wait_for()
            page.get_by_role('button', name='品类需求', exact=True).click()
            assert page.get_by_role('button', name='分析品类需求', exact=True).is_enabled()
            page.reload()
            page.get_by_role('heading', name='UI 测试 · 新建调研', exact=True).wait_for()
            page.get_by_role('button', name='删除调研', exact=True).click()
            page.get_by_role('button', name='取消删除', exact=True).click()
            page.get_by_role('heading', name='UI 测试 · 新建调研', exact=True).wait_for()
            page.get_by_role('button', name='删除调研', exact=True).click()
            page.get_by_role('button', name='确认移入回收站', exact=True).click()
            page.get_by_role('status').filter(has_text='移入回收站').wait_for()
            page.get_by_role('button', name='查看回收站', exact=True).click()
            page.get_by_role('button', name='恢复调研', exact=True).wait_for()
            page.get_by_role('button', name='恢复调研', exact=True).click()
            page.get_by_role('heading', name='UI 测试 · 新建调研', exact=True).wait_for()
            page.get_by_role('link', name='管理中心', exact=True).click()
            page.get_by_role('button', name='团队数据源', exact=True).click()
            page.get_by_role('heading', name='YouTube Data API', exact=True).wait_for()
            assert not errors, errors
            print(json.dumps({'desktop_ui': 'passed', 'created_study': True, 'reload_resume': True,
                'evidence_drilldown': True, 'product_adaptation': True, 'youtube_settings': True,
                'step_navigation': True, 'single_source_recollect': True, 'delete_restore': True,
                'manual_evidence_import': True, 'analysis_failure_retry': True,
                'analysis_queued_running': True, 'previous_report_retained': True,
                'team_readonly_copy_resume': True, 'browser_errors': errors}))
            browser.close()
    finally:
        with Session(engine) as session, session.begin():
            session.execute(delete(CategoryStudy).where(CategoryStudy.owner_id == user_id))
            session.execute(delete(CreationProject).where(CreationProject.owner_id == user_id))
            session.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
            session.execute(delete(UserAccount).where(UserAccount.id == user_id))
        engine.dispose()


if __name__ == '__main__':
    main()
