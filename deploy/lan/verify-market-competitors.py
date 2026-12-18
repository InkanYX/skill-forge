"""Read-only release smoke test; no paid queries or production data writes."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from app.market_competitors import CompetitorInput, TermReview, build_opportunities, competitor_report, check_arguments
from app.market_insights import build_market_router

identifier = '11111111-1111-4111-8111-111111111111'
input = CompetitorInput(request_id=identifier, asin='B012345678', user_task='发布只读验证', accept_cost=True)
assert input.mode == 'overview'
assert check_arguments({'page':1},{'type':'object','properties':{'page':{'type':'integer','minimum':1}}})
assert not check_arguments({'page':0},{'type':'object','properties':{'page':{'type':'integer','minimum':1}}})
query = {'id':identifier,'arguments':{'asin':'B012345678','country':'US','mode':'deep'},'status':'partial','error':'范围受限',
         'result':{'modules':{'keywords':{'list':[{'searchTerm':'steel carport'}]}},'coverage':{},'cost_credits':0}}
op = build_opportunities(query,[TermReview(keyword='steel carport',relevance='relevant',basis='钢架产品',own_coverage='missing')],{'facts':'steel frame'})
assert op['items'][0]['own_performance'] is None and '补充自家' in op['items'][0]['action']
report = competitor_report('发布验证',query,{'id':'opportunity','result':op})
assert report['findings'][0]['evidence_refs'][0].endswith('#/result/modules/keywords/list/0')
assert len(report['sources']) == 2
paths = {route.path for route in build_market_router(None).routes}
assert '/api/market-insights/studies/{identifier}/competitor-report' in paths
assert '/api/market-insights/queries/{identifier}/resume-competitor' in paths
print(json.dumps({'status':'ready','competitor_routes':True,'evidence_report':True,'own_performance':None,'paid_calls':0}))
