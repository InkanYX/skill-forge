"""Verify release imports, wire names and report behavior without paid requests."""
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from app.market_insights import MarketClient
from app.market_report import build_market_report
from app.sellersprite import SellerSpriteClient

expected = {'category.search': 'category_search', 'category.report.detail': 'category_report_detail',
            'category.trend': 'category_trend', 'category.top.list': 'category_top_list'}
assert MarketClient.rpc_tool_names == expected
assert SellerSpriteClient.rpc_tool_names['asin.detail'] == 'asin_detail'
calls = []


def handler(request):
    payload = json.loads(request.content)
    if payload['method'] == 'notifications/initialized': return httpx.Response(202)
    if payload['method'] == 'initialize': result = {'protocolVersion': '2025-03-26'}
    else:
        calls.append(payload['params']['name'])
        result = {'structuredContent': {'items': []}}
    return httpx.Response(200, json={'id': payload['id'], 'result': result})


with MarketClient('mock-only', httpx.MockTransport(handler)) as client:
    for alias in expected: client.call(alias, {'marketplace': 'US'})
assert calls == list(expected.values())
study = {'title': 'Release check', 'marketplace': 'US'}
report = build_market_report(study, [], 'sellersprite', '1:2:3', '')
assert len(report['missing']) == 5 and report['sources'] == []
assert not any(section['available'] for section in report['sections'])
print(json.dumps({'status': 'ready', 'mapped_tools': len(calls), 'empty_report_safe': True, 'paid_requests': 0}))
