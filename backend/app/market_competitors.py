"""Bounded competitor research with durable evidence and explicit resumptions."""
import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from datetime import date
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import Literal

from app.market_insights import MarketQuery, XiyouClient, now, query_view, sanitize
from app.market_report import obj, rows, number, fmt
from app.sellersprite import ResearchError
from app.admin_policy import reserve_attempt, QuotaExceeded

COLLECTOR = 'local.competitor.collect'
TOOLS = frozenset(('get_account_credit_quota', 'get_asin_info', 'get_asin_traffic',
                   'get_asin_traffic_trends', 'get_parent_asin_ad_overview', 'get_parent_asin_ad_campaigns',
                   'get_asin_keywords', 'get_parent_asin_ad_campaign_detail', 'get_parent_asin_ad_keywords'))


class CompetitorClient(XiyouClient):
    allowed_tools = TOOLS
    rpc_tool_names = {}

    def call(self, name, arguments):
        if name not in self.allowed_tools: raise ResearchError('此工具未启用。')
        self.sequence += 1
        response = self._post({'jsonrpc': '2.0', 'id': self.sequence, 'method': 'tools/call',
                               'params': {'name': name, 'arguments': arguments}})
        value = response.get('structuredContent')
        if not isinstance(value, dict):
            try:
                value = json.loads('\n'.join(c.get('text', '') for c in response.get('content', []) if c.get('type') == 'text'))
            except (ValueError, TypeError):
                raise ResearchError('来源结果无法解析，费用待确认。', uncertain=True) from None
        if not isinstance(value, dict): raise ResearchError('来源结果格式异常，费用待确认。', uncertain=True)
        if response.get('isError'): value = {**value, 'status': 'tool_error'}
        return value

    def verify_tools(self, required):
        advertised, cursor = {}, None
        for _ in range(10):
            self.sequence += 1
            params = {'cursor': cursor} if cursor else {}
            value = self._post({'jsonrpc': '2.0', 'id': self.sequence, 'method': 'tools/list', 'params': params})
            for tool in rows(value.get('tools')): advertised[tool.get('name')] = tool.get('inputSchema')
            cursor = value.get('nextCursor')
            if not cursor: break
        if not set(required) <= advertised.keys():
            raise ResearchError('西柚当前连接未提供所需工具，已停止；尚未提交收费查询，请管理员核对工具权限。')
        return advertised


class CompetitorInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    mode: Literal['overview', 'deep', 'campaign'] = 'overview'
    max_credits: int = Field(default=30, ge=8, le=1000)
    max_pages: int = Field(default=5, ge=1, le=50)
    user_task: str = Field(min_length=1, max_length=2000)
    source_id: UUID | None = None
    campaign_id: str = Field(default='', max_length=200)
    campaign_type: Literal['', 'sp', 'sb', 'sbv'] = ''
    accept_cost: bool = False

    @model_validator(mode='after')
    def valid(self):
        if not self.user_task.strip(): raise ValueError('请描述本次调研目标。')
        if self.mode == 'campaign' and not (self.source_id and self.campaign_id and self.campaign_type):
            raise ValueError('活动下钻必须从已采集活动中选择。')
        return self


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    max_credits: int = Field(ge=8, le=1000)
    max_pages: int = Field(ge=1, le=50)
    accept_cost: bool = False


def signature(tool, args):
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def data_for(result, name):
    return obj(obj(result.get('modules')).get(name))


def same_parent(data, anchor):
    scope, expected = obj(data.get('scope')), obj(anchor.get('scope'))
    for key in ('country', 'inputAsin', 'parentAsin'):
        if scope.get(key) != expected.get(key): raise ValueError('返回的父体或站点范围变化，已保留原始证据并暂停。')
    if set(scope.get('includedVariationAsins') or []) != set(expected.get('includedVariationAsins') or []):
        raise ValueError('实际纳入的变体集合变化，不能合并不同范围的结果。')
    if data.get('period') != anchor.get('period'): raise ValueError('实际统计期间与父体概览不一致，已暂停。')


class CollectionStop(Exception):
    pass


def check_arguments(value, schema):
    """Check the types, bounds and object fields used by our fixed tool arguments."""
    kinds = schema.get('type', [])
    if isinstance(kinds, str): kinds = [kinds]
    matches = {'object': isinstance(value, dict), 'array': isinstance(value, list), 'string': isinstance(value, str),
               'integer': type(value) is int, 'number': type(value) in (int, float), 'boolean': type(value) is bool, 'null': value is None}
    if kinds and not any(matches.get(kind, False) for kind in kinds): return False
    if 'enum' in schema and value not in schema['enum']: return False
    if 'const' in schema and value != schema['const']: return False
    if isinstance(value, dict):
        properties = obj(schema.get('properties'))
        if any(key not in value for key in schema.get('required', [])): return False
        if schema.get('additionalProperties') is False and any(key not in properties for key in value): return False
        return all(check_arguments(item, obj(properties.get(key))) for key, item in value.items())
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', len(value)): return False
        return all(check_arguments(item, obj(schema.get('items'))) for item in value)
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', len(value)): return False
        if schema.get('pattern') and re.search(schema['pattern'], value) is None: return False
    if type(value) in (int, float) and (value < schema.get('minimum', value) or value > schema.get('maximum', value)): return False
    return True


def process_competitor(engine, identifier, client_type=CompetitorClient):
    """Called after the existing durable queue claims the row; no automatic replay."""
    with Session(engine) as session:
        row = session.get(MarketQuery, identifier)
        config, result, owner = json.loads(row.arguments), json.loads(row.result), row.owner_id
    result.setdefault('calls', [])
    result.setdefault('modules', {})
    result.setdefault('coverage', {})
    result.setdefault('warnings', [])
    result['kind'] = 'competitor'
    result['source_system'] = 'xiyou'
    result['coverage_status'] = 'partial'
    result['cost_credits'] = sum(c.get('cost_credits', 0) for c in result['calls'] if number(c.get('cost_credits')) is not None)
    result['max_credits'] = config['max_credits']
    result['complete'] = False

    def save(status='running', error=''):
        with Session(engine) as session:
            row = session.get(MarketQuery, identifier)
            row.result = json.dumps(sanitize(result), ensure_ascii=False)
            row.status, row.error, row.updated_at = status, error, now()
            if status != 'unknown' and status != 'running': row.active_key = None
            session.commit()

    def require_scope(data):
        scope, period = obj(data.get('scope')), obj(data.get('period'))
        if scope.get('inputAsin') != config['asin'] or scope.get('country') != config['country'] or config['asin'] not in (scope.get('includedVariationAsins') or []):
            raise CollectionStop('父体返回范围未包含目标子体或站点，不能继续下钻。')
        try:
            if date.fromisoformat(period['endDate']) < date.fromisoformat(period['startDate']): raise ValueError()
        except (KeyError, TypeError, ValueError): raise CollectionStop('来源未提供有效的实际日期，不能用系统日期代替。')

    status, error = 'succeeded', ''
    try:
        if any(c.get('status') in ('pending', 'unknown') for c in result['calls']):
            raise ResearchError('存在结果或费用不明的历史请求；已停止，不能自动重发。', uncertain=True)
        with client_type() as client:
            needed = {'get_account_credit_quota'}
            if config['mode'] == 'campaign': needed |= {'get_parent_asin_ad_campaign_detail', 'get_parent_asin_ad_keywords'}
            else:
                needed |= {'get_asin_info', 'get_asin_traffic', 'get_parent_asin_ad_overview'}
                if config['mode'] == 'deep': needed |= {'get_asin_keywords', 'get_parent_asin_ad_campaigns', 'get_asin_traffic_trends'}
            schemas = client.verify_tools(needed)
            context = {'user_task': config['user_task']}
            quota = client.call('get_account_credit_quota', {**context, 'intent_summary': '核对本轮调研可调用状态、总可用额度和单次限额。'})
            result['quota'] = quota
            if quota.get('status') != 200: raise CollectionStop('来源额度查询未成功，未发起收费请求。')
            qdata = obj(quota.get('data'))
            if qdata.get('accountStatus') == 'DISABLED' or qdata.get('callable') is False:
                raise CollectionStop('西柚当前额度或账号限制不允许采集，未发起收费请求。')
            available = number(qdata.get('totalAvailable'))
            single = number(qdata.get('maxSingleCall'))
            if qdata.get('callable') is not True or available is None or single is None:
                raise CollectionStop('西柚未返回可核实的可用额度和单次限额，已暂停收费采集。')

            def call(tool, args, reserve, purpose):
                nonlocal available
                args = {**args, **context, 'intent_summary': purpose}
                key = signature(tool, args)
                cached = next((c for c in result['calls'] if c['key'] == key and c['status'] == 'succeeded'), None)
                if cached: return obj(cached['response'].get('data'))
                schema = obj(schemas.get(tool))
                if not schema or not check_arguments(args, schema):
                    raise CollectionStop('工具实际参数定义无法核对，尚未提交该收费请求：' + tool)
                if result['cost_credits'] + reserve > config['max_credits'] or reserve > available or reserve > single:
                    raise CollectionStop('已达到本轮额度预算或来源单次限额；已保存成功结果，可增加预算后续采。')
                # Checkpoint BEFORE submitting a possibly billable request.
                entry = {'key': key, 'tool': tool, 'arguments': args, 'reserved': reserve, 'status': 'pending', 'created_at': now()}
                result['calls'].append(entry); save()
                try:
                    reserve_attempt(engine, owner, 'research', identifier + ':' + str(len(result['calls'])))
                except QuotaExceeded:
                    entry['status'] = 'failed'; save()
                    raise
                try:
                    raw = client.call(tool, args)
                except ResearchError as exc:
                    entry['status'] = 'unknown'
                    save()
                    raise ResearchError(exc.message, uncertain=True) from None
                entry['response'] = sanitize(raw)
                cost = number(raw.get('cost_credits'))
                if cost is None or cost < 0:
                    entry['status'] = 'unknown'; save()
                    raise ResearchError('来源没有返回有效费用；结果已保留，费用待确认，不继续下单。', uncertain=True)
                entry['cost_credits'] = cost
                result['cost_credits'] += cost
                available -= cost
                success = raw.get('status') == 200 and not obj(raw.get('data')).get('error')
                entry['status'] = 'succeeded' if success else 'failed'; save()
                if raw.get('status') in (401, 403, '401', '403'):
                    raise ResearchError('来源鉴权或权限拒绝；已记录返回费用并停止本轮采集。', auth=True)
                if not success: raise CollectionStop('来源业务查询未成功；实际返回费用已记账，未自动重试。')
                if result['cost_credits'] > config['max_credits']:
                    raise CollectionStop('来源实际扣费超出预留，已停止后续采集；请核对费用。')
                return obj(raw.get('data'))

            base = {'asin': config['asin'], 'country': config['country']}

            def paged(label, tool, args, array_key, reserve, anchor=None):
                collected, identities, total, page_anchor, periods = [], set(), None, None, []
                result['coverage'][label] = {'complete': False, 'received': 0, 'total': None}
                result['modules'][label] = {array_key: collected}
                for page in range(1, config['max_pages'] + 1):
                    data = call(tool, {**args, 'page': page, 'page_size': 20, 'sort_field': 'traffic', 'sort_order': 'desc'},
                                reserve, '分页获取' + label + '，核对实际范围、总数及重复行。')
                    if anchor:
                        try: same_parent(data, anchor)
                        except ValueError as exc: raise CollectionStop(str(exc)) from None
                    if data.get('page') not in (None, page): raise CollectionStop('来源返回页码与请求不一致，不能标记完整。')
                    current_total = data.get('total')
                    if type(current_total) is not int or current_total < 0 or (total is not None and current_total != total):
                        raise CollectionStop('分页总数缺失或发生变化，不能标记完整。')
                    total = current_total
                    period = data.get('queryPeriod') or data.get('period')
                    if page == 1: page_anchor = period
                    elif period != page_anchor: raise CollectionStop('分页实际日期发生变化，不能混合词表。')
                    batch = data.get(array_key)
                    if not isinstance(batch, list) or len(batch) > 20: raise CollectionStop('分页内容或条数异常，不能继续翻页。')
                    for item in batch:
                        identity = (item.get('id'), item.get('type')) if array_key == 'campaigns' else item.get('searchTerm', item.get('keyword'))
                        if not identity or identity in identities or identity == (None, None):
                            raise CollectionStop('分页包含重复或缺少身份的行，可能重复返回第一页；已暂停。')
                        identities.add(identity); collected.append(item)
                    periods.append({'page': page, 'queryPeriod': period, 'scope': data.get('scope'), 'returned': len(batch)})
                    complete = len(collected) == total and data.get('hasMore') is not True
                    result['coverage'][label] = {'complete': complete, 'received': len(collected), 'total': total, 'pages': periods}
                    result['modules'][label] = {array_key: collected, 'period': page_anchor, 'scope': data.get('scope')}
                    save()
                    if len(collected) > total: raise CollectionStop('已返回条数超过总数，不能标记完整。')
                    if complete: return
                    if not batch or data.get('hasMore') is False: raise CollectionStop('来源提前结束分页，已保留不完整结果。')
                raise CollectionStop('已达到本轮页数上限，结果为部分覆盖；可增加页数后续采。')

            if config['mode'] != 'campaign':
                for label, tool, args, reserve, purpose in (
                    ('product', 'get_asin_info', {'country': config['country'], 'asins': [config['asin']]}, 2, '获取竞品标题、规格和五点描述。'),
                    ('overview', 'get_parent_asin_ad_overview', {**base, 'top_n': 10}, 5, '确定父体、实际变体范围及最新七天广告概况。'),
                    ('traffic', 'get_asin_traffic', {'country': config['country'], 'asins': [config['asin']]}, 1, '获取单子体自然与广告流量得分，保持独立口径。')):
                    value = call(tool, args, reserve, purpose)
                    if label in ('product', 'traffic') and not any(e.get('asin') == config['asin'] for e in rows(value.get('entities'))):
                        raise CollectionStop('来源未返回目标 ASIN 的商品或流量记录；已保留返回数据。')
                    if label == 'overview': require_scope(value)
                    result['modules'][label] = value; save()
                anchor = data_for(result, 'overview'); require_scope(anchor)
                if config['mode'] == 'deep':
                    period = anchor['period']
                    cycle = {'startDate': period['startDate'], 'endDate': period['endDate']}
                    gaps = []
                    for task in (
                        lambda: paged('campaigns', 'get_parent_asin_ad_campaigns', {**base, 'cycleFilter': cycle}, 'campaigns', 5, anchor),
                        lambda: paged('keywords', 'get_asin_keywords', base, 'list', 1),
                    ):
                        try: task()
                        except CollectionStop as exc: gaps.append(str(exc))
                    days = (date.fromisoformat(period['endDate']) - date.fromisoformat(period['startDate'])).days + 1
                    try:
                        trend = call('get_asin_traffic_trends', {**base, 'start_date': period['startDate'], 'end_date': period['endDate']},
                                     math.ceil(days / 10), '获取与父体锚定日期相同的子体自然及广告日趋势。')
                        dates = [row.get('date') for row in rows(trend.get('trends'))]
                        if trend.get('asin') != config['asin'] or trend.get('country') != config['country']:
                            raise CollectionStop('趋势返回的 ASIN 或站点不一致，不能合并。')
                        if len(set(dates)) != len(dates) or any(not isinstance(day, str) or not period['startDate'] <= day <= period['endDate'] for day in dates):
                            raise CollectionStop('趋势日期重复或超出已确认的实际日期。')
                        result['modules']['trend'] = trend; save()
                        result['coverage']['trend'] = {'complete': len(dates) == days, 'received': len(dates), 'total': days,
                                                       'dateRangeNotice': trend.get('dateRangeNotice')}
                        if len(dates) != days: gaps.append('日趋势日期存在缺口；不将缺失日期填成零。')
                    except CollectionStop as exc: gaps.append(str(exc))
                    if gaps: raise CollectionStop('；'.join(dict.fromkeys(gaps)))
            else:
                anchor = config['anchor']; require_scope(anchor)
                args = {**base, 'campaign_id': config['campaign_id'], 'campaign_type': config['campaign_type'],
                        'cycleFilter': {key: anchor['period'][key] for key in ('startDate', 'endDate')}}
                detail = call('get_parent_asin_ad_campaign_detail', args, 5, '核对已选活动的变体与展示位置贡献。')
                same_parent(detail, anchor)
                result['modules']['campaign_detail'] = detail
                paged('campaign_keywords', 'get_parent_asin_ad_keywords', args, 'keywords', 5, anchor)
            result['complete'] = True
    except CollectionStop as exc:
        status, error = 'partial', str(exc)
    except (ResearchError, QuotaExceeded) as exc:
        status = 'unknown' if isinstance(exc, ResearchError) and exc.uncertain else 'partial'
        error = exc.message if isinstance(exc, ResearchError) else str(exc)
    except (ValueError, KeyError, TypeError):
        status, error = 'partial', '来源字段、范围或周期核对失败；原始响应和已返回费用均已保存。'
    except Exception:
        status, error = 'unknown', '执行中断；结果或费用待确认，未自动重试。'
    result['finished_at'] = now()
    save(status, error)


def latest_competitors(queries):
    return [q for q in queries if q['section'] == 'competitor' and q['tool'] == COLLECTOR]


def keyword_rows(query):
    result = query['result']
    module = data_for(result, 'campaign_keywords' if query['arguments']['mode'] == 'campaign' else 'keywords')
    return rows(module.get('keywords') if query['arguments']['mode'] == 'campaign' else module.get('list'))


def term_key(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value)).lower().split())


class TermReview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    keyword: str = Field(min_length=1, max_length=300)
    relevance: Literal['relevant', 'unrelated', 'unknown'] = 'unknown'
    intent: Literal['category', 'size', 'material', 'scene', 'function', 'brand', 'other'] = 'other'
    own_coverage: Literal['unknown', 'covered', 'missing', 'paused'] = 'unknown'
    basis: str = Field(default='', max_length=1000)


class OpportunityInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    source_id: UUID
    product_id: UUID | None = None
    product_facts: str = Field(default='', max_length=24000)
    terms: list[TermReview] = Field(min_length=1, max_length=500)
    confirm_team_share: bool = False


def build_opportunities(query, terms, product):
    observed = {term_key(r.get('searchTerm') or r.get('keyword')): (i, r) for i, r in enumerate(keyword_rows(query))}
    output = []
    groups = Counter()
    for term in terms:
        if term_key(term.keyword) not in observed: raise HTTPException(422, '只能分析本轮实际采集到的关键词。')
        index, row = observed[term_key(term.keyword)]
        if term.relevance == 'relevant' and (not product['facts'].strip() or not term.basis.strip()):
            raise HTTPException(422, '确认相关需要产品事实及具体判断依据。')
        action = ('排除不相关' if term.relevance == 'unrelated' else '待核实相关性' if term.relevance == 'unknown' else
                  '已有覆盖，持续观察' if term.own_coverage == 'covered' else '核查已有投放' if term.own_coverage == 'paused' else
                  '补充自家搜索词表现，再判断测试机会' if term.own_coverage == 'missing' else '待核实自家覆盖')
        output.append({**term.model_dump(), 'keyword': row.get('searchTerm') or row.get('keyword'), 'action': action,
                       'source_ref': f'{query["id"]}#/result/modules/{"campaign_keywords/keywords" if query["arguments"]["mode"] == "campaign" else "keywords/list"}/{index}',
                       'competitor_observation': row, 'own_performance': None,
                       'source_system': 'xiyou', 'relevance_source': 'user_confirmed',
                       'confidence': '用户确认' if term.relevance != 'unknown' else '待验证'})
        groups[term.intent] += 1
    if len({term_key(t.keyword) for t in terms}) != len(terms): raise HTTPException(422, '关键词不能重复。')
    phrases = Counter()
    for item in output:
        words = term_key(item['keyword']).split()
        for length in (2, 3):
            phrases.update(set(' '.join(words[i:i+length]) for i in range(len(words)-length+1)))
    return {'kind': 'opportunities', 'source_id': query['id'], 'asin': query['arguments']['asin'], 'country': query['arguments']['country'],
            'product': product, 'items': output, 'intent_counts': dict(groups), 'coverage': query['result'].get('coverage', {}),
            'phrase_counts': [{'phrase': phrase, 'selected_keyword_count': count} for phrase, count in phrases.most_common(30)],
            'limitations': '关键词是第三方观测，不代表真实订单、花费或需求人数。意图分类数量仅针对所选词；自家覆盖是用户确认，尚未导入搜索词报表，不计算自家转化或盈利。',
            'created_at': now()}


def register_competitor_routes(router, engine, require_engine, get_study):
    @router.get('/studies/{identifier}/competitors')
    def competitors(identifier: UUID):
        require_engine()
        with Session(engine) as session:
            get_study(session, identifier)
            return [query_view(q, session) for q in session.scalars(select(MarketQuery).where(
                MarketQuery.study_id == str(identifier), MarketQuery.section.in_(('competitor', 'opportunities'))).order_by(MarketQuery.created_at.desc()))]

    @router.post('/studies/{identifier}/competitors')
    def collect(identifier: UUID, body: CompetitorInput, request: Request):
        require_engine()
        if not body.accept_cost: raise HTTPException(422, '请确认本轮费用上限与采集范围。')
        with Session(engine) as session:
            study = get_study(session, identifier)
            config = body.model_dump(mode='json', exclude={'request_id', 'accept_cost', 'source_id'}) | {'country': study.marketplace}
            if body.mode == 'campaign':
                source = session.get(MarketQuery, str(body.source_id))
                if not source or source.study_id != study.id or source.tool != COLLECTOR or source.status in ('queued', 'running', 'unknown'):
                    raise HTTPException(422, '请从本项目已完成或部分完成的竞品研究选择活动。')
                original = json.loads(source.arguments); result = json.loads(source.result)
                campaigns = rows(data_for(result, 'campaigns').get('campaigns'))
                if original['asin'] != body.asin or not any(c.get('id') == body.campaign_id and c.get('type') == body.campaign_type for c in campaigns):
                    raise HTTPException(422, '活动ID和类型必须来自本轮竞品清单。')
                config['anchor'] = data_for(result, 'overview')
                config['source_id'] = source.id
            key = signature(COLLECTOR, config)
            existing = session.scalar(select(MarketQuery).where(MarketQuery.request_id == str(body.request_id)))
            if existing:
                if existing.study_id != study.id or existing.cache_key != key: raise HTTPException(409, '请求编号已用于其他调研。')
                return query_view(existing, session)
            active_key = signature(study.id, [body.asin, body.mode, body.campaign_id, body.campaign_type])
            active = session.scalar(select(MarketQuery).where(MarketQuery.active_key == active_key))
            if active: return query_view(active, session)
            from app.market_insights import xiyou_key
            if not xiyou_key(): raise HTTPException(409, '管理员尚未配置公共西柚 MCP。')
            row = MarketQuery(id=str(uuid4()), study_id=study.id, owner_id=(request.state.user or {}).get('id', 'local'),
                request_id=str(body.request_id), active_key=active_key, cache_key=key, provider='xiyou', section='competitor', tool=COLLECTOR,
                arguments=json.dumps(config, ensure_ascii=False), status='queued', result='{}', error='', created_at=now(), updated_at=now())
            session.add(row)
            try: session.commit()
            except IntegrityError:
                session.rollback()
                raise HTTPException(409, '同范围调研已提交，请刷新记录。') from None
            return query_view(row)

    @router.post('/queries/{identifier}/resume-competitor')
    def resume(identifier: UUID, body: ResumeInput, request: Request):
        require_engine()
        if not body.accept_cost: raise HTTPException(422, '请确认续采额度。')
        with Session(engine) as session:
            row = session.get(MarketQuery, str(identifier), with_for_update=True)
            if not row or row.tool != COLLECTOR: raise HTTPException(404, '竞品调研不存在。')
            user = request.state.user
            if user and row.owner_id != user['id'] and user.get('role') != 'admin': raise HTTPException(403, '只有发起人和管理员可续采。')
            if row.status not in ('partial', 'failed'): raise HTTPException(409, '请先处理进行中或费用待确认的状态。')
            result, config = json.loads(row.result), json.loads(row.arguments)
            if any(c['status'] in ('pending', 'unknown') for c in result.get('calls', [])):
                raise HTTPException(409, '存在费用或结果不明的调用，不能自动续采；请核对服务商后重新建立调研。')
            if body.max_credits < result.get('cost_credits', 0): raise HTTPException(422, '累计预算不能小于已发生费用。')
            config.update(max_credits=body.max_credits, max_pages=body.max_pages)
            row.arguments, row.status, row.error, row.updated_at = json.dumps(config), 'queued', '', now()
            row.active_key = signature(row.study_id, [config['asin'], config['mode'], config['campaign_id'], config['campaign_type']])
            try: session.commit()
            except IntegrityError:
                session.rollback()
                raise HTTPException(409, '同范围已有进行中的调研，请先查看该记录。') from None
            return query_view(row)

    @router.get('/competitor-products')
    def products(request: Request):
        from app.database import CreationProject
        require_engine()
        with Session(engine) as session:
            return [{'id': row.id, 'title': row.title} for row in session.scalars(select(CreationProject).where(
                CreationProject.owner_id == (request.state.user or {}).get('id', 'local'), CreationProject.kind == 'product',
                CreationProject.deleted_at.is_(None)).order_by(CreationProject.updated_at.desc()))]

    @router.post('/studies/{identifier}/opportunities')
    def opportunities(identifier: UUID, body: OpportunityInput, request: Request):
        from app.database import CreationProject, CreationDocument
        require_engine()
        if not body.confirm_team_share: raise HTTPException(422, '请确认本次产品事实和判断将随调研对团队共享。')
        with Session(engine) as session:
            study = get_study(session, identifier)
            source = session.get(MarketQuery, str(body.source_id))
            if not source or source.study_id != study.id or source.tool != COLLECTOR or source.status in ('queued', 'running'):
                raise HTTPException(422, '关键词来源不属于本次竞品研究。')
            product = {'id': None, 'title': '手动产品事实', 'facts': body.product_facts, 'confirmed': False}
            if body.product_id:
                row = session.get(CreationProject, str(body.product_id))
                if not row or row.owner_id != (request.state.user or {}).get('id', 'local') or row.kind != 'product':
                    raise HTTPException(404, '个人产品资料不存在。')
                active = json.loads(row.content).get('active', {}).get('analysis')
                doc = session.get(CreationDocument, active) if active else None
                if not doc or doc.project_id != row.id or not doc.confirmed_at: raise HTTPException(409, '请先确认该产品的分析资料。')
                analysis = json.loads(doc.content)
                facts = analysis.get('facts', '')
                product = {'id': row.id, 'title': row.title, 'facts': facts if isinstance(facts, str) else json.dumps(facts, ensure_ascii=False), 'confirmed': True,
                           'document_id': doc.id, 'version': doc.version}
            source_view = query_view(source, session)
            result = build_opportunities(source_view, body.terms, product)
            config = {'source_id': source.id, 'product_id': product['id'], 'terms': [t.model_dump() for t in body.terms]}
            key = signature('local.opportunities', [config, product])
            existing = session.scalar(select(MarketQuery).where(MarketQuery.request_id == str(body.request_id)))
            if existing:
                if existing.study_id != study.id or existing.cache_key != key: raise HTTPException(409, '请求编号已用于其他分析。')
                return query_view(existing, session)
            row = MarketQuery(id=str(uuid4()), study_id=study.id, owner_id=(request.state.user or {}).get('id', 'local'),
                request_id=str(body.request_id), active_key=None, cache_key=key, provider='xiyou', section='opportunities',
                tool='local.opportunities', arguments=json.dumps(config, ensure_ascii=False), result=json.dumps(result, ensure_ascii=False),
                status='succeeded', error='', created_at=now(), updated_at=now())
            session.add(row)
            try: session.commit()
            except IntegrityError:
                session.rollback()
                raise HTTPException(409, '机会分析已保存或请求编号冲突，请刷新记录。') from None
            return query_view(row)

    @router.get('/studies/{identifier}/competitor-report')
    def report(identifier: UUID, source_id: UUID, opportunity_id: UUID | None = None,
               category_id: str = '', provider: Literal['sellersprite', 'xiyou'] = 'sellersprite', month: str = ''):
        require_engine()
        with Session(engine) as session:
            study = get_study(session, identifier)
            source = session.get(MarketQuery, str(source_id))
            if not source or source.study_id != study.id or source.tool != COLLECTOR: raise HTTPException(404, '竞品调研不存在。')
            opportunity = session.get(MarketQuery, str(opportunity_id)) if opportunity_id else None
            if opportunity_id and not opportunity: raise HTTPException(404, '机会分析不存在。')
            if opportunity and (opportunity.study_id != study.id or opportunity.tool != 'local.opportunities' or json.loads(opportunity.arguments)['source_id'] != source.id):
                raise HTTPException(422, '机会分析必须引用当前竞品研究。')
            output = competitor_report(study.title, query_view(source), query_view(opportunity) if opportunity else None)
            if category_id:
                from app.market_report import build_market_report
                if len(category_id) > 400 or (month and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month)):
                    raise HTTPException(422, '类目或月份格式不正确。')
                if provider == 'xiyou' and not month: raise HTTPException(422, '类目报告需要指定自然月。')
                snapshots = [query_view(q, session) for q in session.scalars(select(MarketQuery).where(MarketQuery.study_id == study.id))]
                output['market_report'] = build_market_report({'title': study.title, 'marketplace': study.marketplace, 'notes': study.notes},
                                                             snapshots, provider, category_id, month)
                source_ids = {s['id'] for s in output['market_report']['sources']}
                output['market_source_records'] = [s for s in snapshots if s['id'] in source_ids]
            return output


def competitor_report(title, query, opportunity=None):
    result, config = query['result'], query['arguments']
    modules = obj(result.get('modules'))
    findings = []
    def finding(title, observation, basis, meaning, validation, ref, confidence='直接观测'):
        pointer = ref if ref.startswith('#/arguments/') else '#/result/' + ref.removeprefix('#/')
        findings.append({'title': title, 'observation': observation, 'basis': basis, 'meaning': meaning,
                         'validation': validation, 'confidence': confidence, 'evidence_refs': [query['id'] + pointer]})
    overview = obj(modules.get('overview')) or obj(config.get('anchor'))
    for item in rows(obj(modules.get('product')).get('entities')):
        if item.get('asin') == config['asin']:
            finding('产品定位与事实', str(item.get('title') or config['asin']),
                    '商品资料快照；品牌 '+str(item.get('brand') or '未提供')+'；五点 '+json.dumps(item.get('bulletPoint'), ensure_ascii=False),
                    '先核对规格与用途，再解释关键词相关性，不能把竞品特性自动视为自家卖点。',
                    '对照自家已确认的产品资料，验证可比性。', '#/modules/product')
    for item in rows(obj(modules.get('traffic')).get('entities')):
        if item.get('asin') == config['asin']:
            finding('目标子体流量快照', '自然得分 '+fmt(item.get('organicTraffic'))+'；广告得分 '+fmt(item.get('advertisingTraffic'))+'。',
                    '来源近七天子体快照，准确起止日未提供时不与父体期间合并。',
                    '观测得分不是实际点击、订单或广告花费。', '查看同范围日趋势及缺失日期。', '#/modules/traffic')
    trend = obj(modules.get('trend'))
    if trend:
        dates = sorted(str(r.get('date')) for r in rows(trend.get('trends')))
        finding('目标子体日趋势覆盖', f'实际返回 {len(dates)} 个日期；'+('至'.join([dates[0], dates[-1]]) if dates else '无日数据'),
                str(trend.get('dateRangeNotice') or '来源未提供日期范围说明。'),
                '自然与广告按同一天分列；缺失值不填零，不据此推断下降原因。', '核实可比日期及流量变化，结合词表做解释。', '#/modules/trend')
    if overview:
        scope, period = obj(overview.get('scope')), obj(overview.get('period'))
        finding('父体竞争范围', f'父体 {scope.get("parentAsin") or "未提供"}，实际纳入 {len(scope.get("includedVariationAsins") or [])} 个变体；活动数 {fmt(overview.get("campaignCount"))}。',
                f'{period.get("startDate")} 至 {period.get("endDate")}；变体范围 '+('未截断' if scope.get('truncated') is False else '已截断' if scope.get('truncated') is True else '未知'),
                '概览榜单只是头部展示，不能替代完整活动与词表。', '检查活动清单、变体范围和缺失模块。',
                '#/modules/overview' if modules.get('overview') else '#/arguments/anchor')
        for item in rows(overview.get('trafficDistribution')):
            if number(item.get('shareOfTotalTraffic')) is not None:
                finding('父体流量结构 · '+str(item.get('source')), '来源观测份额 '+fmt(item['shareOfTotalTraffic'], True)+'。',
                        '同一父体、实际统计期间内的来源分母。', '可用于判断获流结构，不能解释为真实广告花费或订单占比。',
                        '结合词表与产品相关性核实策略。', '#/modules/overview/trafficDistribution' if modules.get('overview') else '#/arguments/anchor/trafficDistribution')
    detail = obj(modules.get('campaign_detail'))
    if detail:
        target = next((v for v in rows(detail.get('variations')) if v.get('asin') == config['asin']), {})
        contribution = number(target.get('traffic'))
        finding('所选活动与目标子体贡献', f'活动 {config["campaign_id"]} / {config["campaign_type"]}；目标子体贡献 '+fmt(contribution)+'。',
                '本活动返回的变体贡献；正数、明确零和未返回分别解释。',
                '未提供广告组层；不能据此推断匹配方式、竞价或实际预算。', '结合本活动完整词表逐词核对产品相关性。', '#/modules/campaign_detail')
    for key, name in [('campaigns', '广告活动'), ('keywords', '子体关键词'), ('campaign_keywords', '活动关键词'), ('trend', '日趋势')]:
        coverage = obj(obj(result.get('coverage')).get(key))
        if coverage:
            finding(name+'覆盖', f'已采集 {coverage.get("received", 0)} / {coverage.get("total")} 条，'+('分页完整。' if coverage.get('complete') else '部分结果。'),
                    '来源总数、实际页数与去重身份核对。', '完整分页仅代表此查询清单完整，不代表全市场或全店。', '缺口可在预算内续采。', '#/coverage/'+key)
    if opportunity:
        for index, item in enumerate(rows(opportunity['result'].get('items'))):
            findings.append({'title': item['keyword'], 'observation': item['action'], 'basis': item['basis'] or '尚无产品相关性依据。',
                'meaning': '关键词覆盖机会，不构成订单或盈利证明。', 'validation': '补充自家搜索词报表后验证，测试应单独记录目标与周期。',
                'confidence': item['confidence'], 'evidence_refs': [item['source_ref'], opportunity['id'] + f'#/result/items/{index}']})
    return {'title': title+' · 竞品与机会研究', 'asin': config['asin'], 'country': config['country'], 'generated_at': now(),
            'findings': findings, 'coverage': result.get('coverage', {}), 'status': query['status'], 'cost_credits': result.get('cost_credits'),
            'error': query['error'], 'sources': [query] + ([opportunity] if opportunity else []),
            'limitations': '自家业绩与竞品观测分列；本报告不修改广告、不推算竞品花费、订单、匹配方式或广告组。未导入自家搜索词表现时只提供待验证候选。'}
