"""Desktop acceptance for answering questions and continuing async comment collection."""
import copy
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'.cache'/'category-browser-tools'))
from playwright.sync_api import sync_playwright, expect


def main():
    project_id='11111111-1111-4111-8111-111111111111'
    doc={'id':'22222222-2222-4222-8222-222222222222','version':1,'confirmed_at':None,
         'content':{'facts':'产品有棚顶和侧帘。','selling_points':'遮阳空间','questions':'1. 侧帘是什么颜色？\n2. 能否宣传抗风雪？'}}
    questions={'document_id':doc['id'],'items':[
        {'id':'color','question':'侧帘是什么颜色？','answer':'','active':True,'status':'unanswered'},
        {'id':'weather','question':'能否宣传抗风雪？','answer':'','active':True,'status':'unanswered'}]}
    research={'enabled':True,'marketplace':'US','own_asin':'B000000001','competitor_asins':[],'reviews_per_asin':20}
    report={'id':'snapshot','settings':research,'created_at':'2026-12-11T10:00:00Z','updated_at':'2026-12-11T10:00:00Z',
        'status':'partial','cache_hit':False,'planned_calls':4,'review_count':0,'warnings':['卖家精灵正在异步采集评论。'],
        'reviews':[],'reviews_pending':True,'retryable':True,'sources':[{'id':'B000000001:critical','tool':'asin.review.list',
        'arguments':{'asin':'B000000001'},'status':'pending','collected_at':None,'data':{'allStarsDone':False}}]}
    project={'id':project_id,'title':'凉亭回答入口测试','kind':'product','source_product_id':None,'revision':1,'stage':'analysis',
        'busy':False,'can_edit':True,'created_at':'2026-12-11T10:00:00Z','updated_at':'2026-12-11T10:00:00Z',
        'analysis_confirmed':False,'settings':{'goal':'有棚顶和侧帘','sku':'DEMO','style':'','image_count':4,
        'planning_model':'planner','image_model':'image','market':'US','language':'en','audience':'','selected_selling_points':''},
        'skill':{'mode':'auto','skills':[],'allow_auto':True},'documents':{'analysis':doc,'brief':None,'prompts':None},
        'history':[dict(doc,stage='analysis',created_at='2026-12-11T10:00:00Z')],'materials':[],'images':[],
        'messages':[],'executions':[],'batches':[],'analysis_questions':questions,'research_settings':research,'market_research':report}
    requests=[];errors=[];unexpected=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,channel='chrome')
        try:
            page=browser.new_page(viewport={'width':1480,'height':1000},reduced_motion='reduce')
            page.on('pageerror',lambda error:errors.append(str(error)))
            def mock(route):
                req=route.request;path=urlsplit(req.url).path.removeprefix('/api/')
                status=200
                if req.method!='GET':
                    body=req.post_data_json;requests.append((path,body))
                    assert body['revision']==project['revision'], 'Stale revision after saving answers'
                    if path.endswith('/analysis-answers'):
                        for item in body['answers']:
                            question=next(q for q in project['analysis_questions']['items'] if q['id']==item['question_id'])
                            question.update(answer=item['answer'],status='draft' if item['answer'] else 'unanswered')
                        project['revision']+=1
                    elif path.endswith('/stages/analysis'):
                        status=202
                        if body.get('apply_answers'):
                            assert project['analysis_questions']['items'][0]['answer']=='本轮使用灰色侧帘。'
                            question=project['analysis_questions']['items'][0]
                            question.update(active=False,status='resolved',explanation='颜色已确认。')
                            current=copy.deepcopy(project['documents']['analysis'])
                            current.update(id='33333333-3333-4333-8333-333333333333',version=2)
                            current['content'].update(facts='用户确认本轮侧帘为灰色。',questions='1. 能否宣传抗风雪？')
                            project['documents']['analysis']=current
                            project['analysis_questions']['document_id']=current['id']
                            project['history'].append(dict(current,stage='analysis',created_at='2026-12-11T10:01:00Z'))
                        else:
                            assert body.get('retry_research') and not body.get('refresh_research')
                        project['revision']+=1
                    else: raise AssertionError('Unexpected mutation '+path)
                    value=project
                elif path=='auth/me':value={'user':{'id':'tester','username':'tester','display_name':'测试员','role':'admin','must_change_password':False},'setup_required':False}
                elif path=='creation-projects/'+project_id:value=project
                elif path=='creation-projects/research-service':value={'configured':True}
                elif path=='creation-projects':value=[]
                elif path=='image-configs':value={'id':'config','model_names':['planner'],'planning_model_name':'planner','model_settings':{},'has_api_key':True}
                elif path=='skill-packages':value=[{'id':'skill','name':'测试技能','description':'产品分析','source':'builtin','current_version':{'id':'v1','label':'1'}}]
                elif path.startswith('product-experience/'):value={'feedback':[],'experiences':[]}
                else:unexpected.append(path);value=[]
                route.fulfill(status=status,content_type='application/json',body=json.dumps(value))
            page.route('**/api/**',mock)
            page.goto(sys.argv[1]+'/#/products?project='+project_id+'&tab=analysis')
            page.wait_for_load_state('networkidle')
            section=page.get_by_role('region',name='回答待确认问题')
            expect(section.get_by_role('textbox')).to_have_count(2)
            expect(section.get_by_role('button',name='保存回答',exact=True)).to_be_disabled()
            expect(page.get_by_role('button',name='继续获取评论',exact=True)).to_be_enabled()
            section.get_by_role('textbox').first.fill('本轮使用灰色侧帘。')
            section.get_by_role('button',name='收起问题',exact=True).click()
            expect(section.get_by_role('textbox').first).not_to_be_visible()
            expect(section.get_by_text('2 项待确认',exact=True)).to_be_visible()
            section.get_by_role('button',name='展开问题',exact=True).click()
            expect(section.get_by_role('textbox').first).to_have_value('本轮使用灰色侧帘。')
            expect(section.get_by_role('button',name='保存回答',exact=True)).to_be_enabled()
            expect(page.get_by_role('button',name='继续获取评论',exact=True)).to_be_disabled()
            section.get_by_role('button',name='保存回答',exact=True).click()
            expect(section.get_by_role('button',name='保存回答',exact=True)).to_be_disabled()
            page.reload();page.wait_for_load_state('networkidle')
            expect(section.get_by_role('textbox').first).to_have_value('本轮使用灰色侧帘。')
            section.get_by_role('button',name='根据回答更新卖点',exact=False).click()
            expect(section.get_by_role('textbox')).to_have_count(1)
            expect(section.get_by_text('能否宣传抗风雪？',exact=True)).to_be_visible()
            expect(page.get_by_role('textbox',name='产品事实与来源')).to_have_value('用户确认本轮侧帘为灰色。')
            section.locator('summary').filter(has_text='查看回答记录').click()
            expect(section.get_by_text('本轮使用灰色侧帘。',exact=True)).to_be_visible()
            section.scroll_into_view_if_needed()
            page.screenshot(path=str(ROOT/'.cache'/'analysis-answers-desktop.png'),full_page=True)
            page.get_by_role('button',name='继续获取评论',exact=True).click()
            page.wait_for_timeout(200)
            assert len(requests)==3, requests
            assert not errors,errors
            assert not unexpected,unexpected
            print('PASS: save/reload answers, apply with latest revision, preserve unanswered question and history, retry comments without refresh; no browser errors.')
        finally:browser.close()


if __name__=='__main__':main()
