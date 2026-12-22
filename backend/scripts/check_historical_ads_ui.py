"""Isolated desktop smoke test. Vite must proxy to port 8077 on port 5189."""
import csv
import io
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))


def main():
    import httpx
    import uvicorn
    from playwright.sync_api import sync_playwright
    from sqlalchemy.orm import Session
    from app.main import create_app
    from app.database import Base,make_engine,UserAccount
    from app.auth import initialize_admin
    from app.historical_ads_worker import HistoricalAdWorker
    from sqlalchemy import select
    folder=ROOT/'.cache'/('historical-ads-ui-'+uuid4().hex[:10]);folder.mkdir()
    engine=make_engine('sqlite:///'+(folder/'test.db').as_posix());Base.metadata.create_all(engine)
    password=secrets.token_urlsafe(24);initialize_admin(engine,'history-preview',password)
    with Session(engine) as session,session.begin():
        session.scalar(select(UserAccount).where(UserAccount.username=='history-preview')).must_change_password=False
    os.environ['SKILL_FORGE_ALLOWED_ORIGINS']='http://127.0.0.1:5189'
    app=create_app(folder/'data',db_url=str(engine.url),enable_auth=True,enable_standard=False,start_image_worker=False)
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=8077,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    worker=HistoricalAdWorker(engine,folder/'data');worker.start()
    def csv_bytes(headers,rows):
        out=io.StringIO(newline='');writer=csv.writer(out);writer.writerow(headers);writer.writerows(rows)
        return out.getvalue().encode('utf-8-sig')
    headers=['预算货币','日期范围','广告主账户 ID','广告主账户名称','广告活动编号','广告活动名称','广告组编号','广告组名称','搜索词','推广的商品编号','推广的商品 SKU-Advertised product SKU','推广的商品站点-Advertised product marketplace','展示量','点击量','总成本','购买量','销售额','已售商品数量']
    row=['EUR','2026年6月1日 - 2026年6月30日','test-account','测试店铺','123456789012345','SPC000026-Campaign','group-1','Group','bike tent','B0CSXKC6B7','sku-1','AMAZON_DE',100,10,'2.30',2,'20.00',2]
    second=[*row];second[1]='2026年7月1日 - 2026年7月31日';second[14]='4.50';second[16]='50.00'
    inner=[*row];inner[1]='2026年6月3日 - 2026年6月7日';inner[14]='1.00'
    try:
        for _ in range(80):
            try:
                if httpx.get('http://127.0.0.1:8077/api/health').status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.1)
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1540,'height':1080},device_scale_factor=1)
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto('http://127.0.0.1:5189/#/historical-ads');page.wait_for_load_state('networkidle')
            page.get_by_label('账号',exact=True).fill('history-preview');page.get_by_label('密码',exact=True).fill(password)
            page.get_by_role('button',name='登录',exact=True).click()
            page.get_by_role('link',name='历史广告分析',exact=True).click()
            page.get_by_role('heading',name='历史广告分析',exact=True).wait_for()
            page.get_by_role('button',name='数据导入',exact=True).click()
            page.locator('.ha-drop input[type=file]').set_input_files([
                {'name':'empty.csv','mimeType':'text/csv','buffer':b''},
                {'name':'june-2026.csv','mimeType':'text/csv','buffer':csv_bytes(headers,[row,row,inner])},
                {'name':'july-2026.csv','mimeType':'text/csv','buffer':csv_bytes(headers,[second])}])
            page.wait_for_function("document.querySelectorAll('.ha-status.review').length===2",timeout=30000)
            assert 'empty.csv' in page.get_by_role('alert').inner_text()
            page.get_by_role('button',name='关闭错误',exact=True).click()
            page.screenshot(path=str(folder/'imports.png'),full_page=True)
            for name in ['june-2026.csv','july-2026.csv']:
                card=page.locator('.ha-batch').filter(has=page.get_by_role('heading',name=name,exact=True))
                card.get_by_role('button',name='确认计入分析',exact=True).click()
                dialog=page.get_by_role('dialog');dialog.get_by_role('checkbox').check()
                dialog.get_by_role('button',name='确认导入',exact=True).click()
                dialog.wait_for(state='hidden')
            page.get_by_role('button',name='搜索词分析',exact=True).click()
            page.get_by_role('button',name='bike tent',exact=True).first.click()
            page.locator('.kw-grid').wait_for()
            page.get_by_label('热力指标').select_option('cvr')
            page.get_by_role('button',name='关闭详情').click()
            page.get_by_label('全选本页').check()
            page.once('dialog',lambda d:d.accept('核心测试词'))
            page.get_by_role('button',name='批量收藏').click()
            page.get_by_text('核心测试词 · 已保存 1 词').wait_for()
            page.get_by_role('button',name='词库管理',exact=True).click()
            page.get_by_role('heading',name='核心测试词').wait_for()
            page.get_by_role('button',name='标记使用').first.click()
            page.get_by_text('词库已更新').wait_for()
            page.get_by_role('button',name='深度分析',exact=True).click()
            page.locator('.kw-curve').wait_for()
            for section in ('变体归组','词根钻取','商品分布','价格带','数据质量'):
                page.get_by_role('button',name=section,exact=True).click()
                page.locator('.kw .ha-table-wrap h3').filter(has_text='报表覆盖' if section=='数据质量' else section).wait_for(timeout=8000)
            page.get_by_role('button',name='流量四象限').click()
            page.locator('.kw-scatter circle').first.click()
            page.locator('.kw-grid').wait_for()
            for label in ['光环成交','需求属性','规格组合','运营日历','新品推广','盈亏反查','当前对比','策略回测','选词与收藏']:
                page.get_by_role('button',name=label,exact=True).click()
                if label=='新品推广':
                    page.get_by_label('运营问题').fill('给我的新品推荐 bike tent')
                    page.locator('.kw-ask button').first.click()
                    page.get_by_text('潜力测试 · 1',exact=True).wait_for(timeout=8000)
                elif label=='运营日历':page.locator('.kw-grid').wait_for()
                elif label=='光环成交':
                    page.locator('.kw summary').filter(has_text='高频光环推广 ASIN').click()
                    page.get_by_text('暂无可核对的光环销售',exact=False).wait_for()
                elif label not in ('盈亏反查','当前对比'):page.locator('.kw .ha-table-wrap:visible').first.wait_for()
                assert not page.locator('.kw [role=alert]').count()
            page.screenshot(path=str(folder/'keywords.png'),full_page=True,animations='disabled')
            page.get_by_role('button',name='运营趋势',exact=True).click()
            page.locator('.hop-plot rect').first.hover()
            page.locator('.hop-tip').filter(has_text='点击量').wait_for()
            page.get_by_role('button',name='词根与需求',exact=True).click()
            page.get_by_role('button',name='bike',exact=True).click()
            page.get_by_role('button',name='关联商品 ↗').first.click()
            page.get_by_role('button',name='B0CSXKC6B7',exact=True).click()
            page.get_by_role('button',name='bike tent',exact=True).first.wait_for()
            page.get_by_role('button',name='传统明细',exact=True).click()
            page.get_by_label('推广 ASIN',exact=True).fill('')
            page.get_by_label('统计口径',exact=True).select_option('safe')
            page.get_by_role('button',name='应用筛选',exact=True).click()
            page.wait_for_function("document.querySelector('.ha-kpis')?.textContent.includes('6.8')")
            page.get_by_role('heading',name='年度趋势',exact=True).wait_for()
            page.get_by_label('趋势周期',exact=True).select_option('month')
            page.get_by_role('button',name='应用筛选',exact=True).click()
            page.get_by_role('heading',name='月度趋势',exact=True).wait_for()
            assert page.locator('.ha-page > .ha-table-wrap tbody tr').count()==2
            def apply_search(value, mode):
                page.get_by_label('搜索关键词',exact=True).fill(value)
                page.get_by_label('搜索词匹配方式',exact=True).select_option(mode)
                with page.expect_response(lambda response: '/historical-ads/analyze' in response.url and response.request.method=='POST') as pending:
                    page.get_by_role('button',name='应用筛选',exact=True).click()
                response=pending.value
                assert response.status==200
                page.wait_for_function("!document.querySelector('.ha-filters button')?.disabled")
                return response.json()
            assert apply_search('bike','broad')['totals']['spend']==6.8
            assert '宽泛匹配：bike' in page.locator('.ha-query-context').inner_text()
            assert apply_search('bike','exact')['rows']==0
            page.locator('.ha-empty').filter(has_text='当前筛选没有可计入的数据').wait_for()
            assert apply_search('','broad')['rows']==2
            with page.expect_response(lambda response: '/historical-ads/analyze' in response.url and response.request.method=='POST') as pending:
                page.locator('.ha-term-link').first.click()
            assert pending.value.json()['search']=={'q':'bike tent','match_mode':'exact'}
            page.wait_for_function("document.querySelector('.ha-query-context')?.textContent.includes('精准匹配：bike tent')")
            assert page.get_by_label('搜索词匹配方式',exact=True).input_value()=='exact'
            apply_search('','broad')
            page.locator('.ha-chart-data summary').click()
            assert page.locator('.ha-month-row').count()==2
            page.locator('.ha-chart-data summary').click()
            page.locator('.ha-kpis').scroll_into_view_if_needed();page.wait_for_timeout(700)
            page.screenshot(path=str(folder/'analysis.png'),full_page=True,animations='disabled')
            shops=page.locator('.ha-filters .ha-multi').first
            shops.locator('summary').click()
            shops.get_by_role('checkbox',name='june',exact=True).check()
            shops.get_by_role('checkbox',name='july',exact=True).check()
            shops.locator('summary').click()
            page.get_by_role('button',name='应用筛选',exact=True).click()
            page.wait_for_function("document.querySelector('.ha-kpis')?.textContent.includes('6.8')")
            page.get_by_label('趋势指标',exact=True).select_option('ctr')
            page.locator('.ha-line-chart circle[role=button]').first.hover()
            page.get_by_role('status').filter(has_text='2026-06').wait_for()
            # Hover well above the plotted dot: the whole time column is interactive.
            chart=page.locator('.ha-line-chart svg');bounds=chart.bounding_box()
            page.mouse.move(bounds['x']+bounds['width']*.08,bounds['y']+bounds['height']*.2)
            tooltip=page.locator('.ha-chart-tooltip');tooltip.wait_for()
            assert '点击率' in tooltip.inner_text() and '10.00%' in tooltip.inner_text()
            page.mouse.move(bounds['x']+bounds['width']*.98,bounds['y']+bounds['height']*.2)
            tooltip.wait_for(state='hidden')
            page.get_by_label('趋势指标',exact=True).select_option('comparison')
            page.locator('.ha-source-files summary').click()
            page.get_by_role('button',name='june-2026.csv',exact=True).click()
            dialog=page.get_by_role('dialog')
            dialog.get_by_role('columnheader',name='预算货币',exact=True).wait_for()
            assert dialog.locator('.ha-raw-table thead th').count()==len(headers)+2
            dialog.get_by_label('去重状态',exact=True).select_option('contained')
            page.wait_for_function("document.querySelector('.ha-dialog .ha-pager')?.textContent.includes('共 1 条')")
            assert dialog.get_by_text('关联第 2 行',exact=True).count()==1
            dialog.screenshot(path=str(folder/'raw-fields.png'))
            dialog.get_by_role('button',name='关闭明细',exact=True).click()
            page.get_by_role('button',name='历史对应关系',exact=True).click()
            page.get_by_role('button',name='导入历史关系',exact=True).click()
            rel_headers=['广告主账户 ID','站点','ASIN','Seller SKU','SPU料号','产品名称','品类','开始日期','结束日期']
            rel=['test-account','DE','B0CSXKC6B7','sku-1','HISTORY001','测试帐篷','户外','','']
            page.locator('.ha-drop input[type=file]').set_input_files({'name':'relations.csv','mimeType':'text/csv','buffer':csv_bytes(rel_headers,[rel])})
            page.wait_for_function("document.querySelectorAll('.ha-status.review').length===1",timeout=30000)
            page.locator('.ha-batch').filter(has=page.get_by_role('heading',name='relations.csv',exact=True)).get_by_role('button',name='确认计入分析',exact=True).click()
            page.get_by_role('dialog').get_by_role('button',name='确认导入',exact=True).click()
            page.get_by_role('dialog').wait_for(state='hidden')
            page.get_by_role('button',name='历史对应关系',exact=True).click()
            page.get_by_role('cell',name='HISTORY001',exact=True).wait_for()
            page.screenshot(path=str(folder/'relations.png'),full_page=True)
            assert errors==[],errors
            browser.close()
        print(json.dumps({'result':'passed','screenshots':str(folder),'flow':'login, batch upload, process, confirm, SQL analysis, relation import','browser_errors':errors}))
    finally:
        worker.stop();server.should_exit=True;thread.join(timeout=10);engine.dispose()


if __name__=='__main__':main()
