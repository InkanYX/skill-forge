"""Generate/inspect the fixed template with simulated evidence; no paid APIs."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'backend/tests'), str(ROOT / '.cache/category-browser-tools')]

from app.joint_research_report import make_report
from test_joint_report_template import complete_fixture


def main():
    config, result, draft = complete_fixture()
    # Synthetic category totals for layout verification only; never live facts.
    category = '2972638011:13400641:13400671'
    config['category'] = 'Storage Sheds'
    result['calls'].extend([
        {'id': 'C007', 'provider': 'sellersprite', 'tool': 'category_search', 'status': 'succeeded',
         'arguments': {'marketplace': 'US'}, 'response': {'items': [
             {'categoryId': category, 'name': 'Patio:Storage Sheds', 'productCount': 2583}]}},
        {'id': 'C008', 'provider': 'sellersprite', 'tool': 'category_report_detail', 'status': 'succeeded',
         'arguments': {'marketplace': 'US', 'categoryId': category, 'dataRange': 'LAST_30_DAYS'},
         'response': {'totalSales': 6000, 'totalRevenue': 300000, 'currency': 'USD', 'sampleProducts': 100,
                      'periodStart': '2026-11-19', 'periodEnd': '2026-12-18'}},
        {'id': 'C009', 'provider': 'sellersprite', 'tool': 'category_report_detail', 'status': 'succeeded',
         'arguments': {'marketplace': 'US', 'categoryId': category, 'dataRange': 'LAST_24_MONTHS'},
         'response': {'currency': 'USD', 'monthlyList': [
             {'statMonth': p['date'], 'totalSales': (i+1)*1000, 'totalRevenue': (i+1)*50000}
             for i,p in enumerate(result['calls'][1]['response']['history'])]}}])
    from app.joint_market_dimensions import DISTRIBUTIONS
    def mock(tool, arguments, response):
        result['calls'].append({'id': f'C{len(result["calls"])+1:03}', 'provider': 'sellersprite',
            'tool': tool, 'status': 'succeeded', 'arguments': {'marketplace': 'US', **arguments},
            'response': response, 'created_at': '2026-12-18T01:00:00Z'})
    mock('asin_detail', {'asins': result['selected_asins']}, {'items': [
        {**p, 'availableDate': '2026-08-01' if i == 0 else '2024-03-01', 'ratings': (i+1)*120}
        for i,p in enumerate(result['calls'][0]['response']['items'])]})
    labels = {'price': ['$0–40', '$40–80', '$80+'], 'sellerType': ['AMZ','FBA','FBM'],
        'sellerNation': ['US','CN','Other'], 'apVideo': ['A+ & Video','A+ only','No A+'],
        'ratingsCount': ['0–100','100–500','500+'], 'ratingValue': ['<4.0','4.0–4.5','4.5+'],
        'shelfTime': ['0–6 months','6–12 months','12+ months'], 'shelfTrend': ['2026-09','2026-10','2026-11']}
    mock('category_trend', {'categoryId': category, 'metrics': list(DISTRIBUTIONS)}, {
        'dataMonth': '202611', 'metrics': [{'metric': metric, 'buckets': [
            {'label': label, 'products': count, 'productShare': count/100, 'sales': count*50, 'salesShare': count/100}
            for label,count in zip(labels[metric], (25,45,30))]} for metric in DISTRIBUTIONS]})
    for dimension, field in (('product','asin'),('brand','brand'),('seller','sellerName')):
        mock('category_top_list', {'categoryId': category, 'dimension': dimension}, {
            'dataMonth': '202611', 'dimension': dimension, 'items': [
                {field: label, 'sales': 500-i*100, 'salesShare': .25-i*.05,
                 'newProducts': 2, 'newSalesRatio': .15} for i,label in enumerate(('Sample A','Sample B','Sample C'))]})
    mock('keyword_related_list', {'seedKeyword': 'bike tent'}, {'items': [
        {'keyword': 'bike tent', 'searchVolume': 2400, 'purchaseRate': .02, 'titleDensity': 4, 'spr': 12, 'month': '202611'}]})
    periods = [p['date'] for p in result['calls'][1]['response']['history']]
    mock('keyword_trend', {'keyword': 'bike tent'}, {'granularity': 'MONTH', 'series': {
        'searchVolume': [{'date': m, 'value': 1000+i*50} for i,m in enumerate(periods)],
        'purchaseRate': [{'date': m, 'value': .015+i*.001} for i,m in enumerate(periods)]}})
    mock('keyword_aba_trend', {'keyword': 'bike tent'}, {'granularity': 'MONTH', 'series': {
        'abaRank': [{'date': m+'-01', 'value': 20000-i*500} for i,m in enumerate(periods)],
        'top3ClickShare': [{'date': m+'-01', 'value': .5-i*.01} for i,m in enumerate(periods)]}})
    for entry in result['calls']:
        entry.setdefault('created_at', '2026-12-18T01:00:00Z')
    report = make_report(config, result, draft)
    output = ROOT / '.cache/reference-report-v3-preview'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'market_report.html').write_text(report['html'], encoding='utf-8')
    (output / 'market_report.md').write_text(report['markdown'], encoding='utf-8')
    (output / 'research_data.json').write_text(json.dumps({'fixture': True, 'config': config, 'calls': result['calls'],
        'report': {k:v for k,v in report.items() if k not in ('html','markdown')}},ensure_ascii=False,indent=2), encoding='utf-8')
    from playwright.sync_api import sync_playwright
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width':1440,'height':1050}, reduced_motion='reduce')
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto((output/'market_report.html').as_uri())
            page.wait_for_load_state('networkidle')
            assert page.locator('[data-metric-slot]').count() == 4
            assert page.locator('[data-visual-slot]').count() >= 3
            assert page.locator('[data-table-slot]').count() == 13  # source audit is downloaded
            assert page.locator('article.report-chapter').count() == 8
            assert page.locator('#chapter-limitations, #chapter-sources').count() == 0
            assert page.locator('svg').count() >= 2
            assert page.locator('.brand-row').count() == 3
            assert page.locator('.kpi').first.inner_text().find('6,000') >= 0
            assert '2026-11-19—2026-12-18' in page.locator('.kpi').first.inner_text()
            assert page.locator('header > details').count() == 1
            assert not page.locator('[data-report-audit]').evaluate('(el)=>el.open')
            page.locator('[data-report-audit] > summary').click()
            assert page.locator('[data-report-audit]').evaluate('(el)=>el.open')
            page.locator('[data-report-audit] > summary').click()
            assert page.locator('body').evaluate('(el)=>el.scrollWidth <= window.innerWidth')
            page.screenshot(path=str(output/'preview-top.png'))
            assert page.locator('[data-visual-slot^="structure_"]').count() == 8
            assert page.locator('[data-visual-slot^="concentration_"]').count() == 3
            assert page.locator('[data-visual-slot="depth_abaRank"]').count() == 1
            for slot in ('market_structure', 'market_concentration', 'entry_profiles', 'keyword_depth'):
                assert not page.locator('[data-detail-slot="'+slot+'"]').evaluate('(el)=>el.open')
            page.locator('[data-detail-slot="keyword_depth"] > summary').click()
            assert page.locator('[data-table-slot="keyword_depth"]').is_visible()
            page.locator('[data-detail-slot="keyword_depth"] > summary').click()
            page.locator('[data-visual-slot="structure_price"]').screenshot(path=str(output/'preview-structure.png'))
            page.locator('[data-visual-slot="depth_abaRank"]').screenshot(path=str(output/'preview-keyword-depth.png'))
            page.locator('#report-overview').screenshot(path=str(output/'preview-charts.png'))
            page.locator('#chapter-competitors').screenshot(path=str(output/'preview-tables.png'))
            page.locator('.sample-table > summary').click()
            page.locator('#product-search').fill('B000000001')
            assert page.locator('#product-table tbody tr:visible').count() == 1
            page.locator('#product-search').fill('不存在的品牌')
            assert page.locator('#product-table tbody tr:visible').count() == 0
            page.locator('#product-search').fill('')
            assert page.locator('#product-table tbody tr:visible').count() == 3
            point = page.locator('svg .chart-hit').first
            point.hover()
            assert '来源：C' in point.locator('title').text_content()
            reference = Path('C:/Users/admin/AppData/Local/Temp/market_report.html')
            if reference.exists():
                page.goto(reference.as_uri())
                page.wait_for_load_state('networkidle')
                page.screenshot(path=str(output/'reference-top.png'))
            assert not errors, errors
        finally:
            browser.close()
    print(json.dumps({'template':report['profile'],'output':str(output),'visible_chapters':8,'internal_tables':14,
        'core_metrics':4,'overview_panels':3,'browser_errors':errors,'mcp_calls':0,'model_calls':0},ensure_ascii=False))


if __name__ == '__main__': main()
