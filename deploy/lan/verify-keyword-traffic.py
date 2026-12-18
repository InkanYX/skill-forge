"""Offline verification of release imports and source contracts; no provider calls."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from app.keyword_rankings import normalize
from app.keyword_traffic import validate_traffic_result
from app.keyword_trends import TOOLS, TrendInput
from app.sellersprite import ResearchError
from uuid import uuid4

assert TOOLS['traffic_summary']=='get_asin_traffic'
assert TOOLS['traffic']=='get_asin_traffic_trends'
assert TOOLS['keyword_counts']=='get_asin_keyword_count_trends'
for kind in ('traffic_summary','traffic','keyword_counts'):
    body=TrendInput(request_id=uuid4(),kind=kind,start_date='2026-11-20',end_date='2026-11-30')
    assert body.kind==kind
parameters={'asin':'B012345678','country':'US','kind':'traffic','start_date':'2026-11-20','end_date':'2026-11-30'}
data={'asin':'B012345678','country':'US','trends':[{'date':'2026-11-25',
    'summaryTraffic':{'organic':183,'advertising':55},'positionTraffic':dict(or_=183,sp=0,sb=13,sbv=42,ac=0,oor=0,sor=0)}]}
data['trends'][0]['positionTraffic']['or']=data['trends'][0]['positionTraffic'].pop('or_')
validate_traffic_result(data,parameters)
data['trends'].append(data['trends'][0])
try: validate_traffic_result(data,parameters)
except ResearchError: pass
else: raise AssertionError('Duplicate dates must not be summed')
record={'items':[{'keyword':'carport','matchedAsins':[{'asin':'B012345678'}]}],'page':{},
    'raw':{'data':{'list':[{'searchTerm':'carport','searchTermZh':'车棚','trafficSummary':{
        'traffic':{'total':238,'organic':183,'advertising':55},'trafficAcquisitionRate':{'total':'1.5','organic':'0'}}}]}}}
row=normalize(record,'B012345678')[0]
assert row['traffic_score']==238 and row['acquisition_rate']==1.5 and row['organic_acquisition_rate']==0
assert row['advertising_acquisition_rate'] is None and row['keyword_zh']=='车棚'
print('PASS: release traffic tools, schema, dates, saved raw metrics, zero/missing and >100% rates; no paid calls.')
