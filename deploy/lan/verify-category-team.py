"""Desktop acceptance of deployed team research using disposable synthetic data."""
import json
import secrets
import sys
from uuid import uuid4

from playwright.sync_api import sync_playwright
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import UserAccount, LoginSession, database_url, make_engine
from app.category_research import CategoryStudy, now
from app.category_sources import evidence


def main():
    url = sys.argv[1].rstrip('/')
    engine = make_engine(database_url())
    author, reader, identifier = [str(uuid4()) for _ in range(3)]
    tag = secrets.token_hex(5)
    username, password = 'research-check-' + tag, secrets.token_urlsafe(24)
    title = '团队共享验收-' + tag
    item = evidence('reddit', 'https://www.reddit.com/r/test/comments/check/carport/',
                    'Synthetic carport assembly feedback for UI verification only.', '界面验收合成证据', now())
    settings = {'keywords': ['carport'], 'market': 'US', 'language': 'en', 'days': 365,
                'sources': ['reddit'], 'asins': [], 'seed_urls': [], 'video_limit': 3,
                'comments_per_video': 30, 'page_limit': 5}
    try:
        with Session(engine) as session, session.begin():
            for uid, name in ((author, 'author-' + tag), (reader, username)):
                session.add(UserAccount(id=uid, username=name, display_name='临时验收账号', password_hash=hash_password(password),
                    role='member', is_active=True, must_change_password=False, failed_attempts=0,
                    locked_until=0, created_at=now()))
            session.add(CategoryStudy(id=identifier, owner_id=author, title=title, status='collected', action='', error='',
                content=json.dumps({'settings': settings, 'evidence': [item], 'source_results': {}}), created_at=now(), updated_at=now()))
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='chrome')
            try:
                page = browser.new_page(viewport={'width': 1500, 'height': 1100})
                errors, calls = [], []
                page.on('pageerror', lambda error: errors.append(str(error)))
                def block_paid(route):
                    calls.append(route.request.url)
                    route.abort()
                page.route('**/api/category-research/studies/*/actions', block_paid)
                page.goto(url + '/#/category-research')
                page.wait_for_load_state('networkidle')
                page.get_by_label('账号', exact=True).fill(username)
                page.get_by_label('密码', exact=True).fill(password)
                page.get_by_role('button', name='登录', exact=True).click()
                page.get_by_role('link', name='品类需求调研', exact=True).click()
                page.get_by_role('button', name='团队调研', exact=True).click()
                page.get_by_label('查找调研', exact=True).fill(tag)
                page.locator('.cr-studies>button').filter(has_text=title).click()
                panel = page.get_by_role('region', name='团队调研详情', exact=True)
                panel.get_by_role('heading', name=title, exact=True).wait_for()
                assert page.get_by_role('button', name='删除调研', exact=True).count() == 0
                assert page.request.delete(url + '/api/category-research/studies/' + identifier).status == 404
                panel.get_by_role('button', name='复制到我的调研', exact=True).click()
                page.get_by_role('heading', name=title + '（副本）', exact=True).wait_for()
                assert page.get_by_role('button', name='我的调研', exact=True).get_attribute('aria-pressed') == 'true'
                page.get_by_role('button', name='删除调研', exact=True).wait_for()
                page.reload()
                page.get_by_role('heading', name=title + '（副本）', exact=True).wait_for()
                assert not calls and not errors
                print(json.dumps({'lan_team_view': True, 'cross_account_copy': True, 'readonly_original': True,
                    'copy_resume': True, 'paid_calls': 0, 'browser_errors': errors}))
            finally:
                browser.close()
    finally:
        with Session(engine) as session, session.begin():
            session.execute(delete(CategoryStudy).where(CategoryStudy.owner_id.in_([author, reader])))
            session.execute(delete(LoginSession).where(LoginSession.user_id.in_([author, reader])))
            session.execute(delete(UserAccount).where(UserAccount.id.in_([author, reader])))
        engine.dispose()


if __name__ == '__main__':
    main()
