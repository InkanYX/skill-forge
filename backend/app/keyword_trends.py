"""Durable, explicitly metered Xiyou rank and listing-event observations."""
import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import String, Text, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.admin_policy import QuotaExceeded, reserve_attempt
from app.database import Base, UserAccount
from app.keyword_rankings import KeywordSnapshot, digest, now
from app.market_insights import XiyouClient, sanitize, xiyou_key
from app.sellersprite import ResearchError, SellerSpriteClient

TOOLS = {'info': 'get_asin_info_trends', 'bsr': 'get_asin_bsr_trends', 'ads': 'get_asin_ad_change_trends',
         'listing': 'get_asin_info_change_trends', 'traffic_summary': 'get_asin_traffic',
         'traffic': 'get_asin_traffic_trends', 'keyword_counts': 'get_asin_keyword_count_trends'}


class KeywordTrend(Base):
    __tablename__ = 'keyword_trends'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(String(36), index=True)
    owner_id: Mapped[str] = mapped_column(String(36), index=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    signature: Mapped[str] = mapped_column(String(64), index=True)
    active_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    parameters: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), index=True)
    result: Mapped[str] = mapped_column(Text, default='{}')
    error: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class TrendClient(XiyouClient):
    allowed_tools = frozenset(TOOLS.values())

    def call(self, name, arguments):
        # Inspect business status after preserving cost_credits, including error responses.
        try:
            return SellerSpriteClient.call(self, name, arguments)
        except ResearchError as error:
            error.message = error.message.replace('卖家精灵', '西柚')
            raise


class TrendInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    kind: Literal['info', 'bsr', 'ads', 'listing', 'traffic_summary', 'traffic', 'keyword_counts']
    keyword: str = Field(default='', max_length=500)
    start_date: date
    end_date: date
    accept_cost: bool = False
    refresh: bool = False

    @model_validator(mode='after')
    def valid(self):
        self.keyword = ''
        if self.start_date > self.end_date or (self.end_date - self.start_date).days > 92:
            raise ValueError('请选择先后顺序正确、跨度不超过93天的日期范围。')
        if self.end_date > datetime.now(timezone.utc).date():
            raise ValueError('不能查询未来日期。')
        if self.kind == 'traffic_summary':
            # This endpoint is always current 7 days; never label it as a historical range.
            self.start_date = self.end_date = datetime.now(timezone.utc).date()
        return self


class ResolveInput(BaseModel):
    checked_provider: Literal[True]
    model_config = ConfigDict(extra='forbid')


def trend_view(row):
    result = json.loads(row.result)
    return {key: getattr(row, key) for key in ('id', 'snapshot_id', 'status', 'error', 'created_at', 'updated_at')} | {
        **json.loads(row.parameters), 'result': result.get('data') if row.status == 'succeeded' else None,
        'cost_credits': result.get('cost_credits'), 'provider': 'xiyou'}


def validate_result(result, parameters):
    if not isinstance(result, dict):
        raise ResearchError('西柚响应格式异常，结果及扣费待确认。', uncertain=True)
    data = result.get('data')
    if result.get('status') != 200 or not isinstance(data, dict) or data.get('error'):
        reason = data.get('reason') if isinstance(data, dict) else None
        if reason == 'NoAvailableDateIntersection':
            raise ResearchError('所选日期超出来源可用范围，请调整日期；不会自动重查。')
        if reason == 'InvalidArguments':
            raise ResearchError('来源不支持当前查询参数，请检查站点、日期和关键词。')
        status = data.get('status') if isinstance(data, dict) else result.get('status')
        if status in (401, 403):
            raise ResearchError('西柚鉴权或权限被拒绝，请联系管理员。', auth=True)
        raise ResearchError('西柚未返回有效趋势，请检查来源权限、额度和数据覆盖；不会自动重发。', uncertain=True)
    if parameters['kind'] in ('traffic_summary', 'traffic', 'keyword_counts'):
        from app.keyword_traffic import validate_traffic_result
        validate_traffic_result(data, parameters)
        return
    if data.get('asin') != parameters['asin'] or data.get('country') != parameters['country'] or not isinstance(data.get('trends'), list):
        raise ResearchError('西柚返回对象或趋势格式与请求不符，结果及扣费待确认。', uncertain=True)
    if parameters['kind'] == 'rank' and data.get('searchTerm') != parameters['keyword']:
        raise ResearchError('来源返回关键词与请求不符，未混用排名；结果及扣费待确认。', uncertain=True)
    for notice in ('dateRangeNotice', 'dataCoverageNotice'):
        if data.get(notice) is not None and not isinstance(data[notice], str):
            raise ResearchError('来源范围说明格式异常，结果及扣费待确认。', uncertain=True)
    for row in data['trends']:
        if not isinstance(row, dict) or not isinstance(row.get('date'), str):
            raise ResearchError('来源趋势日期格式异常，结果及扣费待确认。', uncertain=True)
        try: day = date.fromisoformat(row['date']).isoformat()
        except ValueError: raise ResearchError('来源趋势日期格式异常，结果及扣费待确认。', uncertain=True)
        if not parameters['start_date'] <= day <= parameters['end_date']:
            raise ResearchError('来源数据超出所选日期，未混入当前趋势；结果及扣费待确认。', uncertain=True)
        if parameters['kind'] == 'rank' and (not isinstance(row.get('displayPositions'), list) or any(
                not isinstance(p, dict) or not isinstance(p.get('displayPosition'), str) for p in row['displayPositions'])):
            raise ResearchError('来源排名位置格式异常，结果及扣费待确认。', uncertain=True)
        if parameters['kind'] == 'ads' and (not isinstance(row.get('added'), list) or any(
                not isinstance(p, dict) or any(not isinstance(p.get(k), str) for k in ('campaignId', 'campaignName', 'campaignType')) for p in row['added'])):
            raise ResearchError('来源广告记录格式异常，结果及扣费待确认。', uncertain=True)
        if parameters['kind'] == 'listing':
            for side in ('current', 'previous'):
                listing = row.get(side)
                if listing is not None and (not isinstance(listing, dict) or not isinstance(listing.get('title'), str)
                        or not isinstance(listing.get('image'), dict) or not isinstance(listing['image'].get('url'), str)):
                    raise ResearchError('来源主图或标题格式异常，结果及扣费待确认。', uncertain=True)
        if parameters['kind'] == 'info':
            prices = row.get('priceDistribution')
            if not isinstance(prices, dict) or any(not isinstance(prices.get(k), str) for k in ('display','origin','strikethrough','deal','prime')) or any(not isinstance(prices.get(k), list) or any(not isinstance(v, str) for v in prices[k]) for k in ('coupon','promotion','subscribe','other')):
                raise ResearchError('来源价格与活动格式异常，结果及扣费待确认。', uncertain=True)
        if parameters['kind'] == 'bsr':
            if not isinstance(data.get('categoryTree'), list) or any(not isinstance(c, dict) or not isinstance(c.get('categoryId'), str) or not isinstance(c.get('name'), str) or not isinstance(c.get('root'), bool) for c in data['categoryTree']) or not isinstance(row.get('values'), list) or any(not isinstance(v, dict) or not isinstance(v.get('categoryId'), str) or (v.get('rank') is not None and (type(v['rank']) is not int or v['rank'] < 1)) for v in row['values']):
                raise ResearchError('来源类目排名格式异常，结果及扣费待确认。', uncertain=True)


def process_trend_one(engine, client_type=TrendClient):
    with Session(engine) as session:
        row = session.scalar(select(KeywordTrend).where(KeywordTrend.status == 'queued')
                             .order_by(KeywordTrend.created_at, KeywordTrend.id).limit(1))
        if row is None: return False
        identifier, owner, parameters = row.id, row.owner_id, json.loads(row.parameters)
        claimed = session.execute(update(KeywordTrend).where(KeywordTrend.id == identifier, KeywordTrend.status == 'queued')
                                  .values(status='running', updated_at=now()))
        session.commit()
        if claimed.rowcount != 1: return True
        user = session.get(UserAccount, owner)
        disabled = user is not None and not user.is_active
    result = {}
    try:
        if disabled: raise ResearchError('账号已停用，未提交来源查询。')
        with client_type() as client:
            reserve_attempt(engine, owner, 'research', identifier)
            args = {key: parameters[key] for key in ('asin', 'country', 'start_date', 'end_date')}
            if parameters['kind'] in ('traffic_summary', 'keyword_counts'):
                args['asins'] = [args.pop('asin')]
            if parameters['kind'] == 'traffic_summary':
                args.pop('start_date'); args.pop('end_date')
            if parameters['kind'] == 'rank': args['keyword'] = parameters['keyword']
            args['user_task'] = f"查看ASIN {parameters['asin']}，站点{parameters['country']}，{parameters['start_date']}至{parameters['end_date']}的综合趋势，包括动作、价格变化和活动，体现在同一个图表中。"
            if parameters['kind'] in ('traffic_summary', 'traffic', 'keyword_counts'):
                args['user_task'] = '关键词排名那里能不能加上西柚页面类似于截图这种流量得分和结构，还有其他的一些内容吗'
            args['intent_summary'] = {'info':'获取每日价格和优惠活动', 'bsr':'获取各类目每日BSR', 'ads':'获取新增广告观测记录', 'listing':'获取主图和标题变更',
                'traffic_summary':'获取当前ASIN近7天流量得分、环比和自然广告词数',
                'traffic':'获取指定日期范围每日流量得分及展示位拆解',
                'keyword_counts':'获取指定日期范围头腰尾词和自然获流率分档词数'}[parameters['kind']]
            result = sanitize(client.call(TOOLS[parameters['kind']], args))
        validate_result(result, parameters)
        status, error = 'succeeded', ''
    except QuotaExceeded as exc:
        status, error = 'failed', str(exc)
    except ResearchError as exc:
        status, error = ('unknown' if exc.uncertain else 'failed'), exc.message
    except Exception:
        status, error = 'unknown', '查询中断，结果及扣费待确认；不会自动重发。'
    with Session(engine) as session:
        row = session.get(KeywordTrend, identifier)
        row.status, row.error, row.updated_at = status, error, now()
        row.result = json.dumps(result if isinstance(result, dict) else {}, ensure_ascii=False)
        if status != 'unknown': row.active_key = None
        session.commit()
    return True


def recover_trends(engine):
    with Session(engine) as session:
        session.execute(update(KeywordTrend).where(KeywordTrend.status == 'running').values(status='unknown',
            error='服务重启中断查询，结果及扣费待确认；不会自动重发。', updated_at=now()))
        session.commit()


def build_trend_router(engine):
    router = APIRouter(prefix='/api/keyword-rankings', tags=['keyword-trends'])

    def access(session, identifier, request, edit=False):
        if engine is None: raise HTTPException(503, '趋势查询需要数据库。')
        owner = (request.state.user or {}).get('id', 'local')
        row = session.get(KeywordSnapshot, str(identifier))
        if row is None or (edit and row.owner_id != owner):
            raise HTTPException(404, '查询记录不存在或无权访问。')
        return row, owner

    @router.get('/snapshots/{identifier}/trends')
    def list_trends(identifier: UUID, request: Request):
        with Session(engine) as session:
            snapshot, _ = access(session, identifier, request)
            rows = session.scalars(select(KeywordTrend).where(KeywordTrend.snapshot_id == snapshot.id)
                                   .order_by(KeywordTrend.created_at.desc(), KeywordTrend.id).limit(300))
            return {'items': [trend_view(row) for row in rows]}

    @router.post('/snapshots/{identifier}/trends', status_code=202)
    def submit(identifier: UUID, body: TrendInput, request: Request):
        if not body.accept_cost: raise HTTPException(422, '请先确认西柚查询可能消耗团队 Credits。')
        with Session(engine) as session:
            snapshot, owner = access(session, identifier, request, True)
            values = json.loads(snapshot.parameters)
            if body.kind == 'bsr' and values['marketplace'] not in ('US','CA','MX','BR','UK','DE','FR','ES','IT','JP'):
                raise HTTPException(422, '该站点暂不支持BSR趋势，可查询其他趋势。')
            parameters = {'asin': values['asin'], 'country': values['marketplace'], **body.model_dump(
                mode='json', include={'kind', 'keyword', 'start_date', 'end_date'})}
            signature = digest([snapshot.id, parameters])
            duplicate = session.scalar(select(KeywordTrend).where(KeywordTrend.request_id == str(body.request_id)))
            if duplicate:
                if duplicate.owner_id != owner or duplicate.signature != signature:
                    raise HTTPException(409, '请求编号已用于其他查询。')
                return trend_view(duplicate) | {'cache_hit': True}
            active = session.scalar(select(KeywordTrend).where(KeywordTrend.active_key == signature))
            if active: return trend_view(active) | {'cache_hit': True}
            if not body.refresh:
                cached = session.scalar(select(KeywordTrend).where(KeywordTrend.signature == signature,
                    KeywordTrend.status == 'succeeded', KeywordTrend.created_at >= (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat())
                    .order_by(KeywordTrend.created_at.desc()).limit(1))
                if cached: return trend_view(cached) | {'cache_hit': True}
            if not xiyou_key(): raise HTTPException(409, '请管理员在公共 MCP 设置中配置西柚凭证。')
            row = KeywordTrend(id=str(uuid4()), snapshot_id=snapshot.id, owner_id=owner, request_id=str(body.request_id),
                signature=signature, active_key=signature, parameters=json.dumps(parameters, ensure_ascii=False),
                status='queued', result='{}', error='', created_at=now(), updated_at=now())
            session.add(row)
            try: session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(select(KeywordTrend).where((KeywordTrend.request_id == str(body.request_id)) | (KeywordTrend.active_key == signature)))
                if existing and existing.owner_id == owner and existing.signature == signature:
                    return trend_view(existing) | {'cache_hit': True}
                raise HTTPException(409, '重复请求，请刷新记录。')
            return trend_view(row) | {'cache_hit': False}

    @router.post('/trends/{identifier}/resolve')
    def resolve(identifier: UUID, body: ResolveInput, request: Request):
        with Session(engine) as session:
            row = session.get(KeywordTrend, str(identifier))
            if row is None: raise HTTPException(404, '趋势记录不存在。')
            access(session, row.snapshot_id, request, True)
            if row.status != 'unknown': raise HTTPException(409, '只有待确认的记录需要解除保护。')
            row.status, row.active_key, row.updated_at = 'failed', None, now()
            row.error = '已由用户核对来源任务和扣费记录并解除保护。'
            session.commit()
            return trend_view(row)

    return router
