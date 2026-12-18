import copy
import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.joint_research import (COLLECTOR, ResearchConfig, ResearchSellerClient, ResearchXiyouClient,
    candidates_from, evidence_ref, guard_call, process_joint, skill_bundle)
from app.joint_research_report import make_report
from app.market_insights import MarketQuery, now, process_market_one
from app.sellersprite import ResearchError
from test_auth import accounts, member

ASIN, OTHER = 'B012345678', 'B012345679'
PARENT = 'B099999999'
CONFIG = {'title': 'Bike tent 市场研究', 'marketplace': 'US', 'topic': 'bike tent',
    'start_month': '2025-12', 'end_month': '2026-11', 'category': 'Storage Sheds',
    'max_calls': 35, 'max_units': 35, 'max_credits': 100, 'sample_limit': 40,
    'review_limit': 100, 'keywords': ['bike storage tent'], 'seed_asins': [], 'questions': ''}
PRODUCTS = [{'asin': ASIN, 'parentAsin': PARENT, 'title': 'Bike tent', 'brand': 'Test', 'price': 45, 'sales': 200},
            {'asin': OTHER, 'parentAsin': PARENT, 'title': 'Bike tent blue', 'brand': 'Test', 'price': 45, 'sales': 200}]
FIELDS = lambda index: {key: f'C001#/data/items/{index}/{source}' for key, source in [
    ('asin','asin'),('parent_asin','parentAsin'),('title','title'),('brand','brand'),('price','price'),('sales','sales')]}
CANDIDATES = [{'fields': FIELDS(i), 'include': True, 'relevance': '软质自行车帐篷'} for i in range(2)]


class Seller:
    calls = []
    failure = None
    cost = 1
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def catalog(self): return {'asin_list': {'name': 'asin_list', 'inputSchema': {'type':'object','properties':{
        'marketplace':{'type':'string'},'keyword':{'type':'string'}},'required':['marketplace','keyword'],'additionalProperties':False}}}
    def call(self, tool, args):
        self.calls.append((tool, args))
        if self.failure: raise self.failure
        return {'data': {'items': copy.deepcopy(PRODUCTS)}, 'billing': {'chargedUnits': self.cost, 'remainingUnits': 99}}


class Xiyou(Seller):
    calls = []
    def catalog(self): return {'get_asin_traffic': {'name':'get_asin_traffic','inputSchema':{'type':'object'}}}
    def call(self, tool, args):
        self.calls.append((tool,args))
        return {'status':200,'cost_credits':1,'data':{'series':[{'date':'2025-11','value':15},
            {'date':'2025-12','value':10},{'date':'2026-01','value':None},{'date':'2026-02','value':30}]}}


@pytest.fixture
def db(tmp_path):
    engine = make_engine('sqlite:///'+(tmp_path/'joint.sqlite').as_posix())
    Base.metadata.create_all(engine)
    Seller.calls, Seller.failure, Seller.cost, Xiyou.calls = [], None, 1, []
    yield engine
    engine.dispose()


def job(db, config=None):
    identifier = str(uuid4())
    with Session(db) as session:
        session.add(MarketQuery(id=identifier, study_id=str(uuid4()), owner_id='local', request_id=str(uuid4()),
            active_key=identifier, cache_key=identifier, provider='sellersprite', section='joint-research', tool=COLLECTOR,
            arguments=json.dumps(config or CONFIG), result='{}', status='running', error='', created_at=now(), updated_at=now()))
        session.commit()
    return identifier


def read(db, identifier):
    with Session(db) as session:
        row=session.get(MarketQuery,identifier)
        return row.status, json.loads(row.result), row.error


def execute(db, identifier, steps):
    steps=iter(steps)
    def model(system,payload):
        assert 'SellerSprite' in system and '西柚' in system and '不可信' in system
        assert payload['config']['end_month']=='2026-11'
        step=next(steps)
        if isinstance(step,Exception): raise step
        return copy.deepcopy(step)
    process_joint(db,identifier,clients={'sellersprite':Seller,'xiyou':Xiyou},model=model)


def discovery():
    return [{'complete':False,'call':{'provider':'sellersprite','tool':'asin_list',
        'arguments':{'marketplace':'US','keyword':'bike tent'},'reserve_units':1}},
        {'complete':True,'notes':'仅采集一页，非全市场。','candidates':CANDIDATES}]


def report_draft():
    return {'summary':'可以小批验证升级款。','verdict':'谨慎',
        'sections':[{'title':'竞争与机会','body':'围绕真实的使用需求验证差异化。','refs':['C001#/data/items/0']}],
        'products':CANDIDATES,'charts':[{'title':'需求趋势','unit':'次数','kind':'line','series':[{'name':'研究期搜索量','points':[
            {'label':month,'label_ref':f'C002#/data/series/{i}/date','ref':f'C002#/data/series/{i}/value','scale':1}
            for i,month in enumerate(['2025-11','2025-12','2026-01','2026-02'])]}]}],
        'voc':[],'limitations':['样本并非全量']}


def partial_completion():
    return {'complete': True, 'notes': '模拟来源仅支持基础数据，生成阶段性报告。',
            'unavailable': {slot: '测试来源没有开放该字段或历史采集工具，无法补齐。' for slot in
                ('identity', 'monthly_sales', 'recent_sales', 'keyword_history', 'keyword_yoy', 'reviews', 'keywords', 'traffic',
                 'market_structure', 'entry_barriers', 'keyword_depth')}}


def test_full_staged_collection_evidence_report_versions(db):
    identifier=job(db)
    execute(db,identifier,discovery())
    state,result,_=read(db,identifier)
    assert state=='partial' and result['phase']=='sample' and len(result['candidates'])==2
    assert len(Seller.calls)==1 and not Xiyou.calls
    with Session(db) as session:
        row=session.get(MarketQuery,identifier)
        result['selected_asins']=[ASIN,OTHER];result['phase']='enrichment';row.result=json.dumps(result);row.status='running';session.commit()
    execute(db,identifier,[{'complete':False,'call':{'provider':'xiyou','tool':'get_asin_traffic',
        'arguments':{'country':'US','asins':[ASIN]},'reserve_credits':3}},partial_completion()])
    assert read(db,identifier)[1]['phase']=='report'
    execute(db,identifier,[report_draft()])
    state,result,error=read(db,identifier)
    assert state=='succeeded',error
    r=result['versions'][0]
    assert r['kpis'][1]['value']==1 # two child ASINs, one family
    assert [p['value'] for p in r['charts'][0]['series'][0]['points']]==[10,None,30]
    assert r['usage']=={'sellersprite':1,'xiyou':1}
    assert r['evidence_count']==2 and '<svg' in r['html'] and 'market' not in r.get('base_url','')
    assert '来源' in r['markdown'] and result['skill']['sha256']==skill_bundle()['sha256']
    assert Xiyou.calls[0][1]['intent_summary'].find(ASIN)==-1
    assert len(Seller.calls)+len(Xiyou.calls)==2


def test_uncertain_source_is_checkpointed_and_never_replayed(db):
    identifier=job(db);Seller.failure=ResearchError('响应超时',uncertain=True)
    execute(db,identifier,discovery())
    assert read(db,identifier)[0]=='unknown'
    assert read(db,identifier)[1]['calls'][0]['status']=='unknown'
    execute(db,identifier,[])
    assert len(Seller.calls)==1


@pytest.mark.parametrize('stage', ['initialize', 'catalog'])
def test_connection_mismatch_reconnects_once_before_paid_queries(db, stage):
    instances = []
    class ReconnectSeller(Seller):
        def __init__(self):
            self.index, self.closed = len(instances), False
            instances.append(self)
        def fail(self):
            raise ResearchError('响应未匹配', diagnostic={
                'phase': 'initialize' if stage == 'initialize' else 'handshake',
                'error_type': 'rpc_response_mismatch'})
        def __enter__(self):
            if stage == 'initialize' and self.index == 0:
                self.closed = True
                self.fail()
            return self
        def catalog(self):
            if stage == 'catalog' and self.index == 0: self.fail()
            return super().catalog()
        def __exit__(self, *args): self.closed = True
    identifier = job(db)
    steps = iter(discovery())
    process_joint(db, identifier, clients={'sellersprite': ReconnectSeller, 'xiyou': Xiyou}, model=lambda *_: next(steps))
    state, result, error = read(db, identifier)
    assert state == 'partial' and result['phase'] == 'sample', error
    assert len(instances) == 2 and all(item.closed for item in instances)
    assert len(Seller.calls) == 1
    assert result['usage']['sellersprite'] == 1
    diagnostic = result['connection_diagnostics'][0]
    assert diagnostic['provider'] == 'sellersprite' and diagnostic['retrying'] is True
    assert diagnostic['business_query_started'] is False


@pytest.mark.parametrize('auth,expected_attempts', [(False, 2), (True, 1)])
def test_failed_reconnect_is_bounded_and_preserves_evidence(db, auth, expected_attempts):
    attempts = []
    class BrokenSeller(Seller):
        def catalog(self):
            attempts.append(1)
            raise ResearchError('鉴权被拒绝' if auth else '响应未匹配', auth=auth,
                                diagnostic={'phase': 'handshake', 'error_type': 'rpc_response_mismatch'})
    identifier = job(db)
    execute(db, identifier, discovery())
    previous = read(db, identifier)[1]
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        row.result = json.dumps({**previous, 'phase': 'enrichment', 'selected_asins': [ASIN, OTHER]})
        session.commit()
    process_joint(db, identifier, clients={'sellersprite': BrokenSeller, 'xiyou': Xiyou},
                  model=lambda *_: pytest.fail('Should not invoke model before connection is ready'))
    state, result, error = read(db, identifier)
    assert state == 'partial' and len(attempts) == expected_attempts
    assert result['calls'] == previous['calls'] and result['usage'] == previous['usage']
    assert result['last_source_error']['provider'] == 'sellersprite'
    assert ('鉴权' in error) if auth else ('尚未提交收费查询' in error)


def test_business_mismatch_is_saved_without_reconnect_or_replay(db):
    identifier = job(db)
    Seller.failure = ResearchError('响应未匹配', uncertain=True,
        diagnostic={'phase': 'query', 'business_query_started': True, 'error_type': 'rpc_response_mismatch'})
    execute(db, identifier, discovery())
    state, result, _ = read(db, identifier)
    assert state == 'unknown' and len(Seller.calls) == 1
    assert result['calls'][0]['diagnostic']['error_type'] == 'rpc_response_mismatch'
    assert result['last_source_error']['provider'] == 'sellersprite'
    assert not result.get('connection_diagnostics')


@pytest.mark.parametrize('provider,raw', [
    ('sellersprite', {'error': {'code': 'NOT_FOUND', 'message': '关键词未被月度统计词库收录'},
                     '_tool_error': True, 'billing': {'chargedUnits': 0, 'reason': 'NOT_FOUND'}}),
    ('sellersprite', {'success': False, 'message': '查询失败', 'billing': {'chargedUnits': 2}}),
    ('xiyou', {'status': 500, 'message': '查询失败', 'cost_credits': 3}),
])
def test_definitive_business_failure_continues_other_queries_and_records_fees(db, provider, raw):
    from app.joint_source_status import source_gaps
    class PartialSeller(Seller):
        def call(self, tool, args):
            if args['keyword'] == 'missing word':
                self.calls.append((tool, args))
                return copy.deepcopy(raw)
            return super().call(tool, args)
    class PartialXiyou(Xiyou):
        def catalog(self):
            return {'get_keyword_asin_analysis': {'inputSchema': {'type': 'object'}}}
        def call(self, tool, args):
            self.calls.append((tool, args))
            return copy.deepcopy(raw)
    identifier = job(db)
    failed = {'call': {'provider': provider, 'tool': 'asin_list' if provider == 'sellersprite' else 'get_keyword_asin_analysis',
                       'arguments': {'marketplace': 'US', 'keyword': 'missing word'} if provider == 'sellersprite' else {'country': 'US', 'keyword': 'missing word'}}}
    finish = copy.deepcopy(discovery()[1])
    finish['candidates'] = json.loads(json.dumps(CANDIDATES).replace('C001#', 'C002#'))
    steps = iter([failed, failed, discovery()[0], finish])
    process_joint(db, identifier, clients={'sellersprite': PartialSeller, 'xiyou': PartialXiyou}, model=lambda *_: next(steps))
    state, result, error = read(db, identifier)
    assert state == 'partial' and result['phase'] == 'sample', error
    assert [c['status'] for c in result['calls']] == ['failed', 'succeeded']
    assert result['calls'][0]['response'] == raw
    assert result['usage']['sellersprite'] == (1 + raw['billing']['chargedUnits'] if provider == 'sellersprite' else 1)
    assert result['usage']['xiyou'] == (raw['cost_credits'] if provider == 'xiyou' else 0)
    assert len(source_gaps(result)) == 1
    assert len(Seller.calls) + len(Xiyou.calls) == 2
    assert source_gaps(result)[0]['error_type'] == ('not_found' if raw.get('_tool_error') else 'provider')


@pytest.mark.parametrize('raw,expected', [
    ({'error': {'code': 'NOT_FOUND'}, 'billing': {'chargedUnits': 0}}, 'partial'),
    ({'error': {'code': 401}, 'billing': {'chargedUnits': 0}}, 'failed'),
    ({'error': {'code': 'QUOTA_EXCEEDED'}, 'billing': {'chargedUnits': 0}}, 'failed'),
    ({'error': {'code': 'NOT_FOUND'}}, 'unknown'),
])
def test_missing_data_does_not_bypass_auth_quota_or_unknown_fee_guards(db, raw, expected):
    class FailedSeller(Seller):
        def call(self, tool, args):
            self.calls.append((tool, args))
            return copy.deepcopy(raw)
    identifier = job(db)
    steps = iter([discovery()[0], {'complete': True, 'candidates': []}])
    process_joint(db, identifier, clients={'sellersprite': FailedSeller, 'xiyou': Xiyou}, model=lambda *_: next(steps))
    state, result, error = read(db, identifier)
    assert state == expected and len(Seller.calls) == 1
    if raw.get('billing') is None:
        assert result['calls'][0]['status'] == 'unknown'
    elif raw['error']['code'] == 401:
        assert '鉴权' in error and result['last_source_error']['error_type'] == 'permission'
    elif raw['error']['code'] == 'QUOTA_EXCEEDED':
        assert '额度' in error and result['last_source_error']['error_type'] == 'quota'


def test_explicit_rpc_argument_rejection_records_gap_then_collects_other_data(db):
    class RejectSeller(Seller):
        def call(self, tool, args):
            if args['keyword'] == 'rejected':
                self.calls.append((tool, args))
                raise ResearchError('参数不符合', diagnostic={'phase': 'query', 'rpc_code': -32602})
            return super().call(tool, args)
    identifier = job(db)
    rejected = copy.deepcopy(discovery()[0])
    rejected['call']['arguments']['keyword'] = 'rejected'
    finish = copy.deepcopy(discovery()[1])
    finish['candidates'] = json.loads(json.dumps(CANDIDATES).replace('C001#', 'C002#'))
    steps = iter([rejected, discovery()[0], finish])
    process_joint(db, identifier, clients={'sellersprite': RejectSeller, 'xiyou': Xiyou}, model=lambda *_: next(steps))
    state, result, error = read(db, identifier)
    assert state == 'partial' and result['phase'] == 'sample', error
    assert [c['status'] for c in result['calls']] == ['failed', 'succeeded']
    assert 'billing' not in result['calls'][0]  # No fabricated fee for RPC rejection.
    assert result['usage']['sellersprite'] == 1


def test_rate_limit_pauses_one_source_and_other_source_continues(db):
    class LimitedSeller(Seller):
        def call(self, tool, args):
            self.calls.append((tool, args))
            raise ResearchError('请求频率受限', diagnostic={'phase': 'query', 'http_status': 429,
                                'error_type': 'rate_limit', 'retry_after_seconds': 60})
    class DiscoveryXiyou(Xiyou):
        def catalog(self): return {'get_keyword_asin_analysis': {'inputSchema': {'type': 'object'}}}
        def call(self, tool, args):
            self.calls.append((tool, args))
            return {'status': 200, 'cost_credits': 2, 'data': {'items': copy.deepcopy(PRODUCTS)}}
    finish = copy.deepcopy(discovery()[1])
    finish['candidates'] = json.loads(json.dumps(CANDIDATES).replace('C001#', 'C002#'))
    steps = iter([discovery()[0], {'call': {'provider': 'xiyou', 'tool': 'get_keyword_asin_analysis',
                                          'arguments': {'country': 'US', 'keyword': 'bike tent'}}}, finish])
    payloads = []
    def model(_, payload):
        payloads.append(payload)
        return next(steps)
    identifier = job(db)
    process_joint(db, identifier, clients={'sellersprite': LimitedSeller, 'xiyou': DiscoveryXiyou}, model=model)
    state, result, error = read(db, identifier)
    assert state == 'partial' and result['phase'] == 'sample', error
    assert len(Seller.calls) == len(Xiyou.calls) == 1
    assert result['usage'] == {'sellersprite': 0, 'xiyou': 2}
    assert result['calls'][0]['status'] == 'failed' and 'billing' not in result['calls'][0]
    assert payloads[1]['catalogs']['sellersprite'] == {}
    assert result['source_pauses'][0]['provider'] == 'sellersprite'


def test_all_sources_rate_limited_leave_partial_progress_without_more_calls(db):
    class Limited(Seller):
        def call(self, tool, args):
            self.calls.append((tool, args))
            raise ResearchError('请求频率受限', diagnostic={'error_type': 'rate_limit'})
    class LimitedXiyou(Xiyou):
        def catalog(self): return {'get_keyword_asin_analysis': {'inputSchema': {'type': 'object'}}}
        def call(self, tool, args):
            self.calls.append((tool, args))
            raise ResearchError('请求频率受限', diagnostic={'error_type': 'rate_limit'})
    identifier = job(db)
    steps = iter([discovery()[0], {'call': {'provider': 'xiyou', 'tool': 'get_keyword_asin_analysis',
                                          'arguments': {'country': 'US', 'keyword': 'bike tent'}}}])
    process_joint(db, identifier, clients={'sellersprite': Limited, 'xiyou': LimitedXiyou}, model=lambda *_: next(steps))
    state, result, error = read(db, identifier)
    assert state == 'partial' and '限流' in error
    assert len(result['source_pauses']) == 2
    assert len(Seller.calls) == len(Xiyou.calls) == 1


def test_historical_http_302_error_is_explained_without_unlocking_unknown_charge(db):
    from app.joint_research import run_view
    identifier = job(db)
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        row.status, row.error = 'unknown', '卖家精灵响应未匹配本次请求，未自动重发。'
        row.result = json.dumps({'last_source_error': {'http_status': 302}})
        view = run_view(row, None)
        assert view['status'] == 'unknown'
        assert 'HTTP 302' in view['error'] and '费用待确认' in view['error']
        assert '响应未匹配' in row.error  # Display repair preserves the original audit record.
        assert row.active_key == identifier


def test_successful_queries_survive_model_failure_and_legacy_budgets_are_ignored(db):
    identifier=job(db)
    execute(db,identifier,[discovery()[0],RuntimeError('model unavailable')])
    assert read(db,identifier)[1]['calls'][0]['status']=='succeeded'
    execute(db,identifier,[discovery()[0]])
    assert len(Seller.calls)==1 and '重复' in read(db,identifier)[2]
    limited=job(db,{**CONFIG,'max_units':1})
    execute(db,limited,discovery())
    assert read(db,limited)[1]['phase']=='sample' and len(Seller.calls)==2


def test_actual_cost_over_legacy_reservation_does_not_stop(db):
    identifier=job(db);Seller.cost=2
    execute(db,identifier,discovery())
    assert read(db,identifier)[1]['usage']['sellersprite']==2
    assert read(db,identifier)[1]['phase']=='sample' and not read(db,identifier)[2]


@pytest.mark.parametrize('reservation',[None, '2', 1.5, 0, -1])
def test_xiyou_does_not_require_model_reservations_and_keeps_actual_usage(db,reservation):
    identifier=job(db,{**CONFIG,'max_units':0,'max_credits':0,'max_calls':0})
    steps=discovery()
    steps[0]['call'].pop('reserve_units')
    steps.insert(1,{'complete':False,'call':{'provider':'xiyou','tool':'get_asin_info',
        'arguments':{'country':'US','asin':ASIN},'reserve_credits':reservation}})
    class DiscoveryXiyou(Xiyou):
        def catalog(self): return {'get_asin_info':{'name':'get_asin_info','inputSchema':{'type':'object'}}}
    iterator=iter(steps)
    process_joint(db,identifier,clients={'sellersprite':Seller,'xiyou':DiscoveryXiyou},model=lambda *_:next(iterator))
    state,result,error=read(db,identifier)
    assert state=='partial' and result['phase']=='sample',error
    assert result['usage']=={'sellersprite':1,'xiyou':1}
    assert all('reserved' not in c for c in result['calls'])


def test_retired_budgets_not_exposed_or_passed_to_model(db):
    assert not {'max_calls','max_units','max_credits'} & ResearchConfig(**CONFIG).model_dump().keys()
    identifier=job(db)
    def model(system,payload):
        assert not {'max_calls','max_units','max_credits'} & payload['config'].keys()
        raise ValueError('offline fixture')
    process_joint(db,identifier,clients={'sellersprite':Seller,'xiyou':Xiyou},model=model)
    assert not Seller.calls and not Xiyou.calls


def test_reference_profile_chapters_tables_highlights_and_scores(db):
    from app.joint_report_layout import CHAPTERS
    identifier=job(db);execute(db,identifier,discovery())
    result=read(db,identifier)[1];result['selected_asins']=[ASIN,OTHER]
    draft=report_draft();draft['charts']=[]
    draft['sections'][0]['chapter']='strategy'
    draft['tables']=[{'chapter':'competitors','title':'头部竞品与双源估算对照','note':'本测试仅一个来源，另一来源缺失。',
        'columns':[{'key':'asin','label':'ASIN'},{'key':'sales','label':'来源销量'},{'key':'other','label':'西柚销量'}],
        'rows':[{'cells':{'asin':{'ref':'C001#/data/items/0/asin'},'sales':{'ref':'C001#/data/items/0/sales'},'other':None}}]}]
    draft['highlights']=[{'label':'代表商品近期销量','ref':'C001#/data/items/0/sales','period':'来源近期快照','scope':'单 ASIN 来源口径','unit':'件'}]
    draft['scorecard']=[{'dimension':'竞争强度','score':4,'reason':'已观察到头部产品。','refs':['C001#/data/items/0']},
                        {'dimension':'利润空间','score':8,'reason':'没有成本信息','refs':[]}]
    r=make_report(CONFIG,result,draft)
    assert [x['id'] for x in r['chapters']]==[key for key,_ in CHAPTERS]
    assert r['tables'][0]['rows'][0]['sales']['value']==200
    assert r['highlights'][0]['value']==200
    assert next(s for s in r['scorecard'] if s['dimension']=='利润空间')['score'] is None
    for key,title in CHAPTERS:
        if key in ('limitations', 'sources'):
            assert f'id="chapter-{key}"' not in r['html']
        else:
            assert f'id="chapter-{key}"' in r['html'] and title in r['markdown']
    assert '未取得' in r['html'] and r['highlights'][0]['scope']=='单 ASIN 来源口径'
    assert all(m['value'] is None for m in r['template_metrics']) # no ASIN-to-market relabeling
    assert 'website-report-profile.md' in skill_bundle()['files']
    assert 'data-chart-index="-1"' in r['html'] # keep missing visual slots; no count-to-sales substitute
    assert "#product-table tbody tr" in r['html']
    bad=copy.deepcopy(draft);bad['tables'][0]['rows'][0]['cells']['sales']=999
    with pytest.raises(ValueError): make_report(CONFIG,result,bad)
    bad=copy.deepcopy(draft);bad['tables'][0]['rows'][0]['cells']['sales']={'text':'月销999','refs':['C001#/data/items/0']}
    with pytest.raises(ValueError): make_report(CONFIG,result,bad)
    bad=copy.deepcopy(draft);bad['tables'][0]['rows'][0]['cells']['sales']={'ref':'C001#/data/items/0/sales','unit':'%','scale':100}
    with pytest.raises(ValueError): make_report(CONFIG,result,bad)


@pytest.mark.parametrize('patch',[{'end_month':'2099-01'},{'start_month':'2026-12','end_month':'2026-11'},
    {'marketplace':'XX'},{'seed_asins':['INVALID']},{'review_limit':500},{'start_month':'2024-01'}])
def test_invalid_scope_rejected(patch):
    with pytest.raises(ValueError): ResearchConfig(**{**CONFIG,**patch})


def test_schema_scope_and_review_guards():
    config=ResearchConfig(**CONFIG).model_dump()
    with pytest.raises(ValueError): guard_call(config,{},'discovery','sellersprite','asin_list',{'marketplace':'CA','keyword':'test'},{})
    with pytest.raises(ValueError): guard_call(config,{},'enrichment','sellersprite','asin_review_list',{'marketplace':'US','asin':OTHER},{})
    with pytest.raises(ValueError): guard_call(config,{'selected_asins':[ASIN]},'enrichment','sellersprite','asin_review_list',{'marketplace':'US','asin':ASIN,'limit':500},{})
    with pytest.raises(ValueError): guard_call(config,{},'discovery','sellersprite','asin_list',{'marketplace':'US'}, {})
    with pytest.raises(ValueError): evidence_ref([], 'C001#/fake')


def family_scope(response=None, **call_patch):
    return {'selected_asins': [ASIN], 'calls': [{
        'id': 'C001', 'provider': 'sellersprite', 'tool': 'asin_detail',
        'status': 'succeeded', 'response': response or {'data': {'items': PRODUCTS}},
        **call_patch,
    }]}


@pytest.mark.parametrize('batch', [False, True])
def test_selected_child_verified_parent_allowed_but_sibling_blocked(batch):
    result = family_scope()
    args = {'marketplace': 'US', **({'asins': [ASIN, PARENT]} if batch else {'asin': PARENT})}
    guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_sales_trend', args, {})
    with pytest.raises(ValueError, match=OTHER):
        guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_detail',
                   {'marketplace': 'US', 'asins': [PARENT, OTHER]}, {})
    assert result['scope_rejection']['asins'] == [OTHER]
    guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_review_list', args, {})
    assert 'scope_rejection' not in result


@pytest.mark.parametrize('patch', [
    {'status': 'failed'}, {'status': 'unknown'}, {'status': 'pending'},
    {'tool': 'asin_review_list'},
    {'response': {'data': {'text': f'{ASIN} parent {PARENT}'}}},
    {'response': {'data': {'items': [{'asin': OTHER, 'parentAsin': PARENT}]}}},
    {'response': {'data': {'items': PRODUCTS}, '_tool_error': True}},
    {'response': {'data': {'items': PRODUCTS}, 'success': False}},
])
def test_unverified_parent_cannot_expand_scope(patch):
    result = family_scope(**patch)
    result['candidates'] = [{'asin': ASIN, 'parent_asin': PARENT}]
    with pytest.raises(ValueError, match=PARENT):
        guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_sales_trend',
                   {'marketplace': 'US', 'asin': PARENT}, {})


def test_xiyou_parent_scope_and_asin_normalization():
    result = family_scope({'data': {'scope': {'inputAsin': ASIN, 'parentAsin': PARENT}}},
                          provider='xiyou', tool='get_asin_variations')
    guard_call(CONFIG, result, 'enrichment', 'xiyou', 'get_asin_order_trends',
               {'country': 'US', 'asins': f'{ASIN.lower()}, {PARENT.lower()}'}, {})
    with pytest.raises(ValueError, match='研究站点'):
        guard_call(CONFIG, result, 'enrichment', 'xiyou', 'get_asin_order_trends',
                   {'country': 'CA', 'asin': PARENT}, {})
    with pytest.raises(ValueError, match='评论采样量'):
        guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_review_list',
                   {'marketplace': 'US', 'asin': PARENT, 'limit': 500}, {})


def test_sellersprite_flat_v2_response_parent_scope():
    result = family_scope({'items': [{'asin': ASIN, 'parent': PARENT}]}, tool='asin_list')
    guard_call(CONFIG, result, 'enrichment', 'sellersprite', 'asin_sales_trend',
               {'marketplace': 'US', 'asin': PARENT}, {})


def test_parent_query_reuses_saved_evidence_without_extra_source_calls(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(selected_asins=[ASIN], phase='enrichment')
        row.result, row.status = json.dumps(result), 'running'
        session.commit()
    def model(system, payload):
        assert set(payload['allowed_asins']) == {ASIN, PARENT}
        if len(payload['evidence']['query_history']) == 1:
            return {'call': {'provider': 'xiyou', 'tool': 'get_asin_traffic',
                             'arguments': {'country': 'US', 'asins': [PARENT]}}}
        return partial_completion()
    process_joint(db, identifier, clients={'sellersprite': Seller, 'xiyou': Xiyou}, model=model)
    status, result, error = read(db, identifier)
    assert status == 'partial' and result['phase'] == 'report', error
    assert len(Seller.calls) == len(Xiyou.calls) == 1
    assert result['usage'] == {'sellersprite': 1, 'xiyou': 1}


def test_incomplete_collection_can_offer_report_without_claiming_complete(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(selected_asins=[ASIN], phase='enrichment')
        row.result, row.status = json.dumps(result), 'running'
        session.commit()
    execute(db, identifier, [{'complete': True}, {'complete': True}])
    status, result, error = read(db, identifier)
    assert status == 'partial' and result['phase'] == 'report'
    assert result['data_requirements'] and '缺口' in error
    assert len(Seller.calls) == 1 and len(Xiyou.calls) == 0
    assert result['phase'] == 'report' and result['collection_complete'] is False
    assert result['unavailable_data']['monthly_sales']


def test_report_escapes_html_rejects_invented_metrics_and_review_frequency(db):
    identifier=job(db);execute(db,identifier,discovery())
    result=read(db,identifier)[1]
    result['selected_asins']=[ASIN,OTHER];result['phase']='report'
    reviews=[{'id':'r1','date':'2026-02-10','rating':1,'content':'Zip failed'},
        {'id':'r2','date':'2026-03-01','rating':5,'content':'Easy setup'},
        {'id':'old','date':'2024-01-01','rating':1,'content':'Older'}]
    result['calls'].append({'id':'C002','provider':'xiyou','status':'succeeded','tool':'get_asin_traffic',
        'created_at':now(),'arguments':{},'billing':{'cost_credits':1},'response':{'data':{'series':[
            {'date':m,'value':v} for m,v in [('2025-11',15),('2025-12',10),('2026-01',None),('2026-02',30)]],'reviews':reviews}}})
    draft=report_draft();draft['summary']='<script>window.evil=1</script>'
    draft['sections'][0]['body']='<img src=x onerror=alert(1)>'
    draft['voc']=[{'topic':'Setup and zip','positive_refs':['C002#/data/reviews/1'],
        'negative_refs':['C002#/data/reviews/0','C002#/data/reviews/0','C002#/data/reviews/2']}]
    r=make_report(CONFIG,result,draft)
    assert '<img src=x' not in r['html'] and '&lt;img' in r['html']
    assert '<script>window.evil' not in r['html']
    assert r['voc'][0]['positive']==1 and r['voc'][0]['negative']==1
    assert 'fetch(' not in r['html'] and 'https://' not in r['html']
    draft['charts'][0]['series'][0]['points'][1]['ref']='C002#/data/missing'
    with pytest.raises(ValueError): make_report(CONFIG,result,draft)
    draft=report_draft();draft['charts'][0]['series'][0]['points'][1]['label']='2026-11'
    with pytest.raises(ValueError): make_report(CONFIG,result,draft)


@pytest.mark.parametrize('client_type', [ResearchSellerClient,ResearchXiyouClient])
def test_rpc_handshake_catalog_and_paid_business_error_preserved(client_type):
    seen=[]
    def handler(request):
        body=json.loads(request.content);seen.append((body,dict(request.headers)))
        if body['method']=='initialize': return httpx.Response(200,headers={'Mcp-Session-Id':'sid'},json={'id':0,'result':{'protocolVersion':'2025-03-26'}})
        if body['method']=='notifications/initialized': return httpx.Response(202)
        result={'tools':[{'name':'asin_list','inputSchema':{}},{'name':'get_asin_info','inputSchema':{}},{'name':'external.call','inputSchema':{}}]} if body['method']=='tools/list' else {'isError':True,'structuredContent':{'error':{'message':'failed'},'billing':{'chargedUnits':1}}}
        return httpx.Response(200,json={'id':body['id'],'result':result})
    with client_type('not-a-real-key',httpx.MockTransport(handler)) as client:
        catalog=client.catalog()
        assert 'external.call' not in catalog
        tool=next(iter(catalog))
        result=client.call(tool,{'marketplace':'US'})
        assert result['_tool_error'] and result['billing']['chargedUnits']==1
    assert seen[-1][1]['mcp-session-id']=='sid'
    assert 'not-a-real-key' not in json.dumps([x[0] for x in seen])


def test_routes_idempotent_team_read_only_and_download_snapshot(accounts,monkeypatch):
    admin,_,engine,_=accounts
    monkeypatch.setattr('app.joint_research.shared_key',lambda:'test')
    monkeypatch.setattr('app.market_insights.xiyou_key',lambda:'test')
    monkeypatch.setattr('app.image_configurations.ImageConfigStore.resolve_text',lambda *a:('unused','test','text'))
    body={**CONFIG,'request_id':str(uuid4()),'accept_cost':True}
    created=admin.post('/api/market-insights/research',json=body)
    assert created.status_code==201,created.text
    identifier=created.json()['id']
    assert admin.post('/api/market-insights/research',json=body).json()['id']==identifier
    other,_=member(accounts)
    assert other.get('/api/market-insights/research').json()==[]
    assert other.get('/api/market-insights/research?scope=team').json()[0]['id']==identifier
    assert other.post('/api/market-insights/research/'+identifier+'/continue',json={'action':'report'}).status_code==403
    assert admin.post('/api/market-insights/research/'+identifier+'/continue',json={'action':'report'}).status_code==409
    execute(engine,identifier,discovery())
    response=admin.post('/api/market-insights/research/'+identifier+'/continue',json={'action':'confirm_sample','selected_asins':[ASIN],'accept_cost':True})
    assert response.status_code==200,response.text
    execute(engine,identifier,[{'complete':True}])
    response=admin.post('/api/market-insights/research/'+identifier+'/continue',json={'action':'report'})
    assert response.status_code==200,response.text
    draft=report_draft();draft['charts']=[]
    execute(engine,identifier,[draft])
    before=len(Seller.calls)
    base='/api/market-insights/research/'+identifier+'/artifacts/'
    rendered=other.get(base+'market_report.html')
    assert rendered.status_code==200 and 'default-src' in rendered.headers['content-security-policy']
    assert admin.get(base+'market_report.md?download=true').headers['content-disposition'].startswith('attachment')
    raw=other.get(base+'research_data.json?version=1').json()
    assert raw['selected_asins']==[ASIN] and len(raw['calls'])==1
    assert admin.get(base+'market_report.html?version=2').status_code==404
    assert len(Seller.calls)==before # reads never call MCP


def test_dispatch_does_not_treat_joint_as_plain_provider_job(db,monkeypatch):
    identifier=job(db)
    with Session(db) as session:
        row=session.get(MarketQuery,identifier);row.status='queued';session.commit()
    calls=[]
    monkeypatch.setattr('app.joint_research.process_joint',lambda *args,**kwargs:calls.append((args,kwargs)))
    assert process_market_one(db,store='text-store')
    assert calls[0][0][1]==identifier and calls[0][1]['store']=='text-store'


def test_required_utf8_artifact_files_and_no_overwrite(db,tmp_path):
    from types import SimpleNamespace
    identifier=job(db)
    execute(db,identifier,discovery())
    with Session(db) as session:
        row=session.get(MarketQuery,identifier);result=json.loads(row.result)
        result['phase']='report';result['selected_asins']=[ASIN]
        row.result=json.dumps(result);session.commit()
    draft=report_draft();draft['charts']=[]
    store=SimpleNamespace(directory=tmp_path/'data')
    process_joint(db,identifier,store=store,model=lambda *_:copy.deepcopy(draft))
    destination=store.directory/'market-research'/identifier/'v1'
    assert {p.name for p in destination.iterdir()}=={'market_report.html','market_report.md','research_data.json'}
    assert 'Bike tent' in (destination/'market_report.md').read_text(encoding='utf-8')
    assert json.loads((destination/'research_data.json').read_text(encoding='utf-8'))['selected_asins']==[ASIN]
    with Session(db) as session:
        row=session.get(MarketQuery,identifier);result=json.loads(row.result);result['phase']='report';result['report_force_rewrite']=True;row.result=json.dumps(result);session.commit()
    process_joint(db,identifier,store=store,model=lambda *_:copy.deepcopy(draft))
    assert (destination.parent/'v2/market_report.html').is_file()
    assert (destination/'market_report.html').is_file()


def test_unknown_charge_requires_owner_confirmation_and_never_fakes_success(accounts,monkeypatch):
    admin,_,engine,_=accounts
    monkeypatch.setattr('app.joint_research.shared_key',lambda:'test')
    monkeypatch.setattr('app.market_insights.xiyou_key',lambda:'test')
    monkeypatch.setattr('app.image_configurations.ImageConfigStore.resolve_text',lambda *a:('unused','test','text'))
    created=admin.post('/api/market-insights/research',json={**CONFIG,'request_id':str(uuid4()),'accept_cost':True}).json()
    identifier=created['id']
    with Session(engine) as session:
        row=session.get(MarketQuery,identifier)
        row.status='unknown';row.result=json.dumps({'phase':'discovery','usage':{'sellersprite':0,'xiyou':0},
            'calls':[{'id':'C001','status':'unknown','provider':'sellersprite','tool':'asin_list','key':'key'}]});session.commit()
    other,_=member(accounts)
    base='/api/market-insights/research/'+identifier
    body={'call_id':'C001','charged':1,'note':'已核对服务商账单'}
    assert other.post(base+'/resolve-charge',json=body).status_code==403
    assert admin.post(base+'/continue',json={'action':'continue','accept_cost':True}).status_code==409
    response=admin.post(base+'/resolve-charge',json=body)
    assert response.status_code==200,response.text
    value=response.json()
    assert value['usage']['sellersprite']==1 and value['calls'][0]['status']=='failed'
    assert value['status']=='partial'
    assert admin.post(base+'/resolve-charge',json=body).status_code==409
