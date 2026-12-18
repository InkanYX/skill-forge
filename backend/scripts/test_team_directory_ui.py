"""Desktop team directory acceptance; synthetic data and no external requests."""
import json
import sys
import re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'.cache'/'category-browser-tools'))
from playwright.sync_api import sync_playwright


def main():
    base_url=sys.argv[1]
    accounts=[{'id':'alice','name':'Alice'},{'id':'bob','name':'Bob'},{'id':'empty','name':'暂无作品的同事'}]
    def item(sid,title,kind,owner='alice',source=None):
        return {'id':sid,'project_id':sid+'-project','title':title,'kind':kind,'source_product_id':source,
            'author':{'id':owner,'name':owner.title()},'can_manage':False,'visibility':'team','version':1,
            'source_revision':2,'updated_at':'2026-12-11T01:00:00Z','image_count':3,'material_count':2}
    items=[item('product','凉棚产品资料','product'),item('plan-a','庭院场景套图','plan',source='product-project'),
        item('plan-b','Premium A+ 方案','plan',source='product-project'),item('other','车棚产品资料','product'),
        item('other-plan','车棚套图','plan',source='other-project'),item('orphan','历史完整创作','legacy'),
        item('bob-product','Bob 产品资料','product',owner='bob')]
    snapshot={'settings':{},'history':[],'materials':[],'images':[],'batches':[],'feedback':[],'experiences':[]}
    def image(identifier):
        return {'id':identifier,'shot_name':identifier,'status':'succeeded','size':'1464x600',
            'model_name':'test','prompt':'test','parent_job_id':None,'review':{},'references':[],'reference_roles':[]}
    versions={**snapshot,'images':[image('old-image'),image('latest-image')],
        'final_job_ids':['latest-image'],'batches':[
            {'execution_id':'v2','version_number':2,'job_ids':['old-image'],'created_at':'2026-12-10T01:00:00Z'},
            {'execution_id':'v4','version_number':4,'job_ids':['latest-image'],'created_at':'2026-12-11T01:00:00Z'}]}
    errors=[];mutations=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,channel='chrome')
        try:
            page=browser.new_page(viewport={'width':1500,'height':1000},reduced_motion='reduce')
            page.on('pageerror',lambda e:errors.append(str(e)))
            def mock(route):
                req=route.request;path=req.url.split('/api/',1)[1].split('?',1)[0]
                assert req.method=='GET', 'Unexpected mutation: '+path
                if '/files/' in path:
                    route.fulfill(status=200,content_type='image/svg+xml',body='<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="#426d51"/></svg>')
                    return
                if path=='auth/me': value={'user':{'id':'bob','username':'bob','display_name':'Bob','role':'admin','must_change_password':False},'setup_required':False}
                elif path=='creation-projects':value=[]
                elif path=='team-shares/directory':
                    mine='mine=true' in req.url
                    value={'items':[i for i in items if not mine or i['author']['id']=='bob'],
                        'accounts':[a for a in accounts if not mine or a['id']=='bob']}
                elif path.startswith('team-shares/'):
                    sid=path.split('/')[-1]
                    detail=versions if sid=='plan-a' else {**snapshot,'images':[image('legacy-image')]} if sid=='orphan' else snapshot
                    value=next(i for i in items if i['id']==sid)|{'snapshot':detail}
                else:raise AssertionError('Unexpected API: '+path)
                route.fulfill(status=200,content_type='application/json',body=json.dumps(value))
            page.route('**/api/**',mock)
            page.goto(base_url+'/#/team');page.wait_for_load_state('networkidle')
            section=page.locator('.team-sharing')
            assert section.get_by_role('heading',name='团队账号',exact=True).count()==1
            assert section.locator('.team-directory-person').count()==3
            assert section.get_by_role('heading',name='凉棚产品资料',exact=True).count()==0
            page.screenshot(path=str(ROOT/'.cache'/'team-directory-accounts.png'),full_page=True)
            section.locator('.team-directory-person').filter(has_text='Alice').click()
            section.get_by_role('heading',name='Alice的产品资料',exact=True).wait_for()
            assert section.locator('.team-directory-product').count()==2
            assert section.get_by_role('heading',name='Bob 产品资料',exact=True).count()==0
            section.locator('.team-directory-product').filter(has_text='凉棚产品资料').click()
            section.get_by_role('heading',name='图片策划',exact=True).wait_for()
            assert section.locator('.team-project-card').count()==2
            assert section.get_by_role('heading',name='车棚套图',exact=True).count()==0
            assert 'account=alice' in page.url and 'product=product-project' in page.url
            page.reload();page.wait_for_load_state('networkidle')
            section.get_by_role('heading',name='庭院场景套图',exact=True).wait_for()
            page.screenshot(path=str(ROOT/'.cache'/'team-directory-plans.png'),full_page=True)
            section.get_by_label('搜索当前目录').fill('Premium')
            assert section.locator('.team-project-card').count()==1
            section.get_by_label('搜索当前目录').fill('')
            section.locator('.team-project-card').filter(has_text='庭院场景套图').click()
            section.get_by_role('button',name='复制到我的工作区',exact=True).wait_for()
            assert section.get_by_role('link',name='下载完整项目',exact=True).count()==1
            latest=section.get_by_role('checkbox',name=re.compile('第 4 版'))
            older=section.get_by_role('checkbox',name=re.compile('第 2 版'))
            assert latest.is_checked() and not older.is_checked()
            assert section.locator('.task-image-card').count()==1
            assert section.get_by_alt_text('latest-image').count()==1
            older.check()
            assert section.locator('.team-version-gallery').count()==2
            assert section.get_by_alt_text('old-image').count()==1
            latest.uncheck()
            assert section.get_by_alt_text('latest-image').count()==0
            # Polling refresh must preserve a deliberate historical-only choice.
            page.wait_for_timeout(8500)
            assert older.is_checked() and not latest.is_checked()
            older.uncheck()
            assert section.locator('.task-image-card').count()==0
            assert section.get_by_text('尚未选择版本，请勾选要查看的图片版本。').count()==1
            section.get_by_role('button',name='查看全部版本',exact=True).click()
            assert section.locator('.team-version-gallery').count()==2
            section.get_by_role('button',name='仅看最新',exact=True).click()
            assert latest.is_checked() and not older.is_checked()
            page.screenshot(path=str(ROOT/'.cache'/'team-directory-versions.png'),full_page=True)
            # A removed historical choice falls back to the remaining latest
            # version, closes its preview, and displays update errors on old shares.
            older.check();latest.uncheck()
            section.get_by_alt_text('old-image').click()
            section.get_by_role('dialog',name='共享图片预览').wait_for()
            versions['batches']=versions['batches'][1:]
            versions['images']=[image('latest-image')]
            versions['publish_error']='自动共享未完成：共享项目超过2GB，请删除不需要的旧版本后再共享。'
            page.wait_for_timeout(8500)
            assert older.count()==0 and latest.is_checked()
            assert section.get_by_role('dialog',name='共享图片预览').count()==0
            assert section.get_by_alt_text('latest-image').count()==1
            assert '超过2GB' in section.get_by_role('alert').inner_text()
            page.screenshot(path=str(ROOT/'.cache'/'team-directory-deletion-sync.png'),full_page=True)
            section.get_by_role('link',name='返回上一级',exact=True).click()
            section.get_by_role('heading',name='图片策划',exact=True).wait_for()
            section.get_by_role('link',name=re.compile('查看产品资料与分析')).click()
            section.get_by_role('button',name='复制到我的工作区',exact=True).wait_for()
            section.get_by_role('link',name='返回上一级',exact=True).click()
            section.get_by_role('heading',name='Alice的产品资料',exact=True).wait_for()
            section.get_by_role('heading',name='未关联产品的历史作品',exact=True).click()
            section.get_by_role('heading',name='历史完整创作',exact=True).wait_for()
            section.locator('.team-project-card').filter(has_text='历史完整创作').click()
            section.get_by_alt_text('legacy-image').wait_for()
            assert section.get_by_role('checkbox',name=re.compile('项目图片')).is_checked()
            section.get_by_label('团队作品路径').get_by_role('link',name='全部账号').click()
            section.locator('.team-directory-person').filter(has_text='暂无作品的同事').click()
            section.get_by_role('heading',name='暂无共享产品资料',exact=True).wait_for()
            page.goto(base_url+'/#/team?share=plan-b');page.wait_for_load_state('networkidle')
            section.get_by_role('button',name='复制到我的工作区',exact=True).wait_for()
            assert section.get_by_label('图片版本筛选',exact=True).count()==0
            section.get_by_role('link',name='返回上一级',exact=True).click()
            section.get_by_role('heading',name='图片策划',exact=True).wait_for()
            page.goto(base_url+'/#/team?mine=1');page.wait_for_load_state('networkidle')
            page.wait_for_function("document.querySelectorAll('.team-directory-person').length === 1")
            assert section.locator('.team-directory-person').count()==1
            assert 'Bob' in section.locator('.team-directory-person').inner_text()
            assert not errors,errors
            print('PASS: directory navigation; latest/multiple/historical/empty version selection; selection retained on polling; legacy fallback; cross-plan reset; original detail actions. All API calls mocked.')
        finally:browser.close()


if __name__=='__main__':main()
