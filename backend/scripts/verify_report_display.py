"""Check a locally compiled HTML report; never access models or data sources."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.cache/category-browser-tools'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--html', required=True)
    args = parser.parse_args()
    path = Path(args.html).resolve()
    from playwright.sync_api import sync_playwright
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 1050})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(path.as_uri())
            page.wait_for_load_state('networkidle')
            assert page.locator('article.report-chapter').count() == 8
            assert page.locator('#chapter-limitations, #chapter-sources').count() == 0
            assert not page.locator('.sample-table').evaluate('(el)=>el.open')
            assert not page.locator('[data-detail-slot="parent_history"]').evaluate('(el)=>el.open')
            assert not page.locator('#product-table').is_visible()
            assert page.locator('[data-derived-chart]').count() >= 1
            assert page.locator('body').evaluate('(el)=>el.scrollWidth <= innerWidth')
            kpis = page.locator('.kpi').all_inner_texts()
            page.screenshot(path=str(path.parent/'preview-top.png'))
            page.locator('#chapter-competitors').screenshot(path=str(path.parent/'preview-competitors.png'))
            page.locator('.sample-table > summary').click()
            assert page.locator('#product-table').is_visible()
            page.locator('#product-search').fill('no-matching-product-xyz')
            assert page.locator('#product-table tbody tr:visible').count() == 0
            assert not errors, errors
            print(json.dumps({'kpis': kpis, 'derived_charts': page.locator('[data-derived-chart]').count(),
                'browser_errors': errors, 'model_calls': 0, 'mcp_calls': 0}, ensure_ascii=False))
        finally:
            browser.close()


if __name__ == '__main__':
    main()
