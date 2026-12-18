"""Desktop end-to-end interaction with fixture MCP evidence; zero paid calls."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'.cache/category-browser-tools'))
sys.path.insert(0, str(ROOT/'backend'))
sys.path.insert(0, str(ROOT/'backend/tests'))
from playwright.sync_api import sync_playwright
from app.joint_research_report import make_report
from test_joint_research import CONFIG, PRODUCTS, CANDIDATES, FIELDS, ASIN, OTHER, report_draft


def main():
    calls=[{'id':'C001','status':'succeeded','provider':'sellersprite','tool':'asin_list','created_at':'2026-12-17T06:00:00Z',
        'arguments':{'keyword':'bike tent','marketplace':'US'},'billing':{'chargedUnits':1,'remainingUnits':100},'response':{'data':{'items':PRODUCTS}}},
        {'id':'C002','status':'succeeded','provider':'xiyou','tool':'get_asin_traffic','created_at':'2026-12-17T06:01:00Z',
        'arguments':{'country':'US','asins':[ASIN]},'billing':{'cost_credits':1},'response':{'data':{'series':[
            {'date':month,'value':value} for month,value in [('2025-11',15),('2025-12',10),('2026-01',None),('2026-02',30)]]}}}]
    result={'calls':calls,'usage':{'sellersprite':1,'xiyou':1},'selected_asins':[ASIN,OTHER],'phase':'report'}
    draft=report_draft()
    draft['tables']=[{'chapter':'competitors','title':'竞品来源指标对照','note':'测试样本，未取得的来源不补全。',
        'columns':[{'key':'asin','label':'ASIN'},{'key':'sales','label':'来源销量估计'},{'key':'other','label':'另一来源销量'}],
        'rows':[{'cells':{'asin':{'ref':f'C001#/data/items/{i}/asin'},'sales':{'ref':f'C001#/data/items/{i}/sales'},'other':None}} for i in range(2)]}]
    compiled=make_report(CONFIG,result,draft)
    run={'id':'11111111-1111-4111-8111-111111111111','title':CONFIG['title'],'owner_id':'tester','config':copy.deepcopy(CONFIG),
        'status':'partial','phase':'sample','error':'','can_edit':True,'created_at':'2026-12-17T06:00:00Z','updated_at':'2026-12-17T06:01:00Z',
        'usage':{'sellersprite':1,'xiyou':0},'versions':[],'calls':calls[:1],
        'candidates':[{**p,'parent_asin':p['parentAsin'],'selected':True,'relevance':'软质帐篷，纳入样本'} for p in PRODUCTS],
        'selected_asins':[],'collection_notes':'仅样本研究，未声称全市场。'}
    submitted=[];errors=[]
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page(viewport={'width':1580,'height':1100},reduced_motion='reduce')
            page.set_default_timeout(12000)
            page.on('pageerror',lambda e:errors.append(str(e)))
            def mock(route):
                req=route.request;path=req.url.split('/api/',1)[1].split('?',1)[0]
                if path in ('auth/me','auth/session'):
                    value={'user':{'id':'tester','username':'tester','display_name':'测试账号','role':'admin','must_change_password':False},'setup_required':False}
                elif path=='market-insights/services': value={'sellersprite':True,'xiyou':True}
                elif path=='market-insights/research/skills': value={'sha256':'fixture','provenance':{'commit':'9c1ab9b6260174e86dbfd608261ba2bac4d68d2c'},'files':['one']*5}
                elif path=='market-insights/research' and req.method=='POST':
                    submitted.append(req.post_data_json);value=run
                elif path=='market-insights/research': value=[run] if submitted else []
                elif path.endswith('/continue'):
                    body=req.post_data_json;submitted.append(body)
                    if body['action']=='confirm_sample':
                        assert body['selected_asins']==[ASIN]
                        run.update(phase='report',selected_asins=[ASIN],calls=calls,usage=result['usage'])
                    elif body['action']=='refresh':
                        assert body['phase']=='enrichment' and body['accept_cost']
                        run.update(phase='enrichment',status='partial',collection_round=1,
                                   refresh_history=[{'created_at':'2026-12-17T07:00:00Z','phase':'enrichment','collection_round':1,'evidence_count':len(calls)}])
                    else:
                        run.update(phase='complete',status='succeeded',versions=[{'version':1,'created_at':'2026-12-17T06:02:00Z','summary':compiled['summary'],'verdict':'谨慎'}])
                    value=run
                elif '/artifacts/market_report.html' in path:
                    route.fulfill(status=200,content_type='text/html; charset=utf-8',body=compiled['html']);return
                elif path=='market-insights/research/'+run['id']: value=run
                else: value=[]
                route.fulfill(status=200,content_type='application/json',body=json.dumps(value,ensure_ascii=False))
            page.route('**/api/**',mock)
            page.goto((sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:5183')+'/#/market-research');page.wait_for_load_state('networkidle')
            assert page.get_by_role('heading',name='先定义市场，再寻找机会').is_visible()
            page.get_by_label('调研名称',exact=True).fill('Bike tent 市场研究')
            page.get_by_label('产品关键词',exact=True).fill('bike tent')
            assert page.get_by_text('本次累计预算',exact=True).count()==0
            page.get_by_text('我已确认研究范围',exact=False).click()
            page.get_by_role('button',name='开始发现样本 →').click()
            assert not {'max_calls','max_units','max_credits'} & submitted[0].keys()
            page.get_by_role('heading',name='确认需要研究的商品').wait_for()
            page.get_by_label('纳入 '+OTHER).uncheck()
            page.get_by_role('button',name='确认 1 个样本，开始联合调研').click()
            assert not {'max_calls','max_units','max_credits'} & submitted[1].keys()
            page.get_by_role('button',name='用已有数据生成报告').click()
            frame=page.frame_locator('iframe[title="市场研究可视化报告"]')
            frame.get_by_role('heading',name=CONFIG['title'],exact=False).wait_for()
            assert frame.locator('[data-visual-slot]').count()>=3
            frame.get_by_label('搜索商品样本').fill(ASIN)
            assert frame.locator('#product-table tbody tr:visible').count()==1
            assert frame.locator('.report-chapter[id^="chapter-"]').count()==10
            assert frame.get_by_role('navigation',name='报告目录').is_visible()
            frame.locator('#chapter-competitors details.support summary').click()
            assert frame.get_by_role('heading',name='竞品来源指标对照',exact=True).is_visible()
            assert frame.locator('#chapter-competitors details.support tbody tr:visible').count()==2
            frame.locator('#chapter-demand details.support summary').click()
            point=frame.locator('svg[aria-label="需求趋势"] .chart-hit').first
            point.hover()
            tooltip=point.locator('title').text_content()
            assert 'C002' in tooltip and '2025-12' in tooltip
            frame.locator('body').evaluate('() => window.scrollTo(0, 0)')
            page.locator('iframe').scroll_into_view_if_needed()
            page.locator('iframe').screenshot(path=str(ROOT/'.cache/joint-report-v2-preview.png'))
            page.screenshot(path=str(ROOT/'.cache/joint-market-ui-20261217.png'),full_page=True)
            assert page.get_by_role('link',name='HTML ↓',exact=True).get_attribute('href').endswith('version=1&download=true')
            before=len(submitted)
            page.get_by_role('button',name='查看确认样本',exact=True).click()
            assert page.get_by_role('heading',name='确认需要研究的商品').is_visible()
            assert page.get_by_label('纳入 '+ASIN).is_checked()
            assert not page.get_by_label('纳入 '+OTHER).is_checked()
            assert not page.locator('iframe').count()
            page.get_by_role('button',name='查看发现样本',exact=True).click()
            assert page.get_by_role('heading',name='发现范围与已有样本').is_visible()
            page.get_by_role('button',name='查看联合调研',exact=True).click()
            assert page.get_by_role('heading',name='联合调研数据',exact=True).is_visible()
            assert len(submitted)==before # stage navigation is entirely read-only
            page.get_by_role('button',name='更新调研数据（另存一轮）',exact=True).click()
            page.get_by_text('数据更新与样本选择历史',exact=True).wait_for()
            assert len(run['versions'])==1 and len(run['calls'])==2
            page.reload();page.wait_for_load_state('networkidle')
            page.get_by_role('button',name='查看报告完成',exact=True).click()
            page.frame_locator('iframe').locator('[data-visual-slot="keyword_history"]').wait_for()
            assert not errors,errors
            assert len(submitted)==4
            print('PASS: desktop creation, samples, report, read-only stage navigation, refresh preserving reports/data and reload; no paid requests.')
        finally: browser.close()


if __name__=='__main__': main()
