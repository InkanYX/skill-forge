"""Team-visible ASIN keyword snapshots with owner-controlled paid queries."""
import csv
import hashlib
import io
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import Boolean, String, Text, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.admin_policy import QuotaExceeded, reserve_attempt
from app.database import Base, UserAccount
from app.market_insights import MARKETS, sanitize
from app.sellersprite import ResearchError, SellerSpriteClient, shared_key

TOOL = 'keyword_asin_list'
PAGE_SIZE = 50


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class KeywordSnapshot(Base):
    __tablename__ = 'keyword_snapshots'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), index=True)
    author: Mapped[str] = mapped_column(String(80))
    signature: Mapped[str] = mapped_column(String(64), index=True)
    parameters: Mapped[str] = mapped_column(Text)
    shared: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str] = mapped_column(String(40))


class KeywordPage(Base):
    __tablename__ = 'keyword_pages'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(String(36), index=True)
    owner_id: Mapped[str] = mapped_column(String(36), index=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    active_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    cursor: Mapped[int] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), index=True)
    result: Mapped[str] = mapped_column(Text, default='{}')
    error: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class KeywordClient(SellerSpriteClient):
    allowed_tools = frozenset((TOOL,))


class Parameters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    marketplace: str
    provider: Literal['sellersprite', 'xiyou'] = 'sellersprite'
    data_range: Literal['LAST_30_DAYS', 'LAST_7_DAYS', 'MONTH'] = 'LAST_30_DAYS'
    month: str = Field(default='', pattern=r'^(|\d{4}-(0[1-9]|1[0-2]))$')
    traffic_type: Literal['ALL', 'ORGANIC', 'ADS'] = 'ALL'

    @field_validator('asin', 'marketplace', mode='before')
    @classmethod
    def uppercase(cls, value):
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode='after')
    def valid_period(self):
        if self.provider == 'xiyou' and (self.data_range == 'LAST_30_DAYS' or (self.data_range == 'MONTH' and not self.month)):
            raise ValueError('西柚请选择近7天，或指定归档月份。')
        if self.provider == 'sellersprite' and self.data_range == 'LAST_7_DAYS':
            raise ValueError('近7天仅支持西柚来源。')
        if self.data_range != 'MONTH' and self.month:
            raise ValueError('仅归档月查询可以指定月份。')
        if self.marketplace not in MARKETS:
            raise ValueError('请选择支持的站点。')
        if self.data_range == 'LAST_30_DAYS' and self.month:
            raise ValueError('近30天查询不应指定归档月份。')
        if self.month and self.month > datetime.now(timezone.utc).strftime('%Y-%m'):
            raise ValueError('不能查询未来月份。')
        return self


class Submission(Parameters):
    provider: Literal['sellersprite', 'xiyou'] = 'xiyou'
    data_range: Literal['LAST_30_DAYS', 'LAST_7_DAYS', 'MONTH'] = 'LAST_7_DAYS'
    request_id: UUID
    refresh: bool = False
    accept_cost: bool = False


class PageInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    cursor: int = Field(ge=PAGE_SIZE, le=3000-PAGE_SIZE)
    accept_cost: bool = False


class SharingInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shared: bool


class ResolveInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    checked_provider: Literal[True]


def arguments(parameters, cursor):
    result = {'asins': [parameters['asin']], 'marketplace': parameters['marketplace'],
        'dataRange': parameters['data_range'], 'variationScope': 'CURRENT',
        'orderField': 'trafficShare', 'orderDesc': True, 'page': {'cursor': cursor, 'size': PAGE_SIZE},
        'includeFields': ['keyword', 'searchVolume', 'trafficShare', 'trafficWordTypes',
                          'updatedTime', 'matchedAsins']}
    if parameters['month']:
        result['month'] = parameters['month'].replace('-', '')
    if parameters['traffic_type'] != 'ALL':
        result['trafficWordType'] = [parameters['traffic_type']]
    return result


def number(value, rank=False):
    if isinstance(value, bool) or value is None or value == '': return None
    try: value = float(value)
    except (ValueError, TypeError): return None
    if not math.isfinite(value) or value < 0 or (rank and (value < 1 or not value.is_integer())): return None
    return int(value) if value.is_integer() else value


def rank_position(rank, per_page=48):
    value = number(rank, True)
    if value is None: return ''
    return f'P{(value - 1) // per_page + 1}-{(value - 1) % per_page + 1}'


def normalize(result, asin):
    if not isinstance(result, dict) or not isinstance(result.get('items'), list) or not isinstance(result.get('page'), dict):
        raise ResearchError('关键词响应格式不完整，结果及扣费待确认。', uncertain=True)
    from app.keyword_traffic import keyword_metrics
    raw = result.get('raw', {})
    data = raw.get('data', {}) if isinstance(raw, dict) else {}
    source_rows = data.get('list', []) if isinstance(data, dict) else []
    metrics = {row['searchTerm'].strip().casefold(): keyword_metrics(row) for row in source_rows
               if isinstance(row, dict) and isinstance(row.get('searchTerm'), str)} if isinstance(source_rows, list) else {}
    records = []
    for item in result['items']:
        if not isinstance(item, dict) or not isinstance(item.get('keyword'), str) or not item['keyword'].strip():
            continue
        matches = item.get('matchedAsins') or []
        match = next((m for m in matches if isinstance(m, dict) and m.get('asin') == asin), {})
        records.append({**metrics.get(item['keyword'].strip().casefold(), {}), 'keyword': item['keyword'].strip(), 'natural_rank': number(match.get('rank'), True),
            'ad_rank': number(match.get('adRank'), True), 'search_volume': number(item.get('searchVolume')),
            'traffic_share': number(match.get('trafficShare')),
            'traffic_types': [str(t) for t in item.get('trafficWordTypes', [])] if isinstance(item.get('trafficWordTypes'), list) else [],
            'updated_at': item.get('updatedTime'), 'ad_rank_at': match.get('adRankTime'),
            'positions': item.get('positions', []), 'natural_rank_at': item.get('naturalRankTime')})
    return records


def page_view(page):
    result = json.loads(page.result)
    return {key: getattr(page, key) for key in ('id', 'cursor', 'status', 'error', 'created_at', 'updated_at')} | {
        'billing': result.get('billing'), 'cost_credits': result.get('cost_credits'), 'source_time': result.get('snapshotTime')}


def pages_for(session, identifier):
    return list(session.scalars(select(KeywordPage).where(KeywordPage.snapshot_id == identifier)
                               .order_by(KeywordPage.created_at, KeywordPage.id)))


def snapshot_view(session, row, user, detail=True):
    pages = pages_for(session, row.id)
    latest = {}
    successful = {}
    for page in pages:
        latest[page.cursor] = page
        if page.status == 'succeeded': successful[page.cursor] = page
    # Follow only the server-returned cursor chain; failed or missing pages are not silently skipped.
    merged, observed, cursor, source = {}, [], 0, {}
    while cursor in successful and cursor not in observed:
        page = successful[cursor]
        source = json.loads(page.result)
        for record in normalize(source, json.loads(row.parameters)['asin']):
            merged[record['keyword'].casefold()] = record
        observed.append(cursor)
        next_cursor = source['page'].get('nextCursor') if source['page'].get('hasMore') else None
        if type(next_cursor) is not int or next_cursor <= cursor or next_cursor + PAGE_SIZE > 3000:
            cursor = None
            break
        cursor = next_cursor
    pending = next((p for p in reversed(pages) if p.status in ('queued', 'running', 'unknown')), None)
    tail = pending or (latest.get(cursor) if cursor is not None else None) or (pages[-1] if pages else None)
    status = tail.status if tail else 'failed'
    if not pending and observed and (cursor is None or cursor not in latest): status = 'succeeded'
    # Automatic team visibility also applies to historical rows stored as private.
    output = {'id': row.id, 'owner_id': row.owner_id, 'author': row.author, 'shared': True,
        'can_edit': row.owner_id == user, 'created_at': row.created_at, **json.loads(row.parameters),
        'status': status, 'loaded_count': len(merged), 'loaded_pages': len(observed),
        'next_cursor': cursor if observed and cursor is not None else None,
        'truncated': bool(source.get('page', {}).get('truncated')) or bool(source.get('page', {}).get('hasMore') and cursor is None),
        'data_month': source.get('dataMonth'), 'source_time': source.get('snapshotTime'),
        'period_start': source.get('periodStart'), 'period_end': source.get('periodEnd'),
        'summary': source.get('summary', {}), 'query_period': source.get('queryPeriod'),
        'provider': json.loads(row.parameters).get('provider', 'sellersprite'), 'error': tail.error if tail else ''}
    if detail:
        output.update(items=list(merged.values()), pages=[page_view(p) for p in pages])
    return output


def comparison(current, baseline):
    if current.get('provider', 'sellersprite') != baseline.get('provider', 'sellersprite'):
        raise HTTPException(422, '不同数据来源不能直接比较排名。')
    keys = ('asin', 'marketplace', 'data_range', 'month', 'traffic_type')
    if any(current[key] != baseline[key] for key in keys):
        raise HTTPException(422, '请对比同站点、同ASIN、同周期和同流量范围的记录。')
    if current['data_range'] == 'MONTH' and current['data_month'] != baseline['data_month']:
        raise HTTPException(422, '实际归档月份不同，请选择同月记录对比。')
    if not current['loaded_pages'] or not baseline['loaded_pages']:
        raise HTTPException(422, '两份记录都需要有成功返回的数据页。')
    old = {i['keyword'].casefold(): i for i in baseline['items']}
    new = {i['keyword'].casefold(): i for i in current['items']}
    rows = []
    for key in dict.fromkeys([*new, *old]):
        before, after = old.get(key), new.get(key)
        value = {'keyword': (after or before)['keyword'], 'observation': 'both' if before and after else 'new' if after else 'missing'}
        value.update(positions_before=(before or {}).get('positions', []), positions_after=(after or {}).get('positions', []))
        for field in ('natural_rank', 'ad_rank'):
            a, b = (before or {}).get(field), (after or {}).get(field)
            value[field + '_before'], value[field + '_after'] = a, b
            value[field + '_change'] = a - b if a is not None and b is not None else None
        for field in ('updated_at', 'ad_rank_at'):
            value[field + '_before'] = (before or {}).get(field)
            value[field + '_after'] = (after or {}).get(field)
        rows.append(value)
    return {'items': rows, 'provider': current.get('provider', 'sellersprite'), 'baseline_id': baseline['id'], 'current_id': current['id'],
        'note': '仅比较同来源记录已加载的关键词。新增/未返回只表示本次收录差异，不代表新进榜或掉榜；近期观测窗口会随查询日期移动。'}


def process_keyword_one(engine, client_type=KeywordClient):
    with Session(engine) as session:
        page = session.scalar(select(KeywordPage).where(KeywordPage.status == 'queued')
                              .order_by(KeywordPage.created_at, KeywordPage.id).limit(1))
        if page is None: return False
        identifier, owner = page.id, page.owner_id
        claimed = session.execute(update(KeywordPage).where(KeywordPage.id == identifier, KeywordPage.status == 'queued')
                                  .values(status='running', updated_at=now()))
        session.commit()
        if claimed.rowcount != 1: return True
        user = session.get(UserAccount, owner)
        disabled = user is not None and not user.is_active
        configuration = json.loads(session.get(KeywordSnapshot, page.snapshot_id).parameters)
        # A latest-archive query may cross a month boundary between manual page clicks.
        if page.cursor > 0 and configuration['data_range'] == 'MONTH':
            first = next((p for p in pages_for(session, page.snapshot_id) if p.cursor == 0 and p.status == 'succeeded'), None)
            actual_month = json.loads(first.result).get('dataMonth') if first else None
            if isinstance(actual_month, str) and len(actual_month) == 6 and actual_month.isdecimal():
                configuration['month'] = actual_month[:4] + '-' + actual_month[4:]
        params = arguments(configuration, page.cursor)
    result = {}
    try:
        if disabled: raise ResearchError('账号已停用，未提交服务商查询。')
        xiyou = configuration.get('provider') == 'xiyou'
        if xiyou:
            from app.xiyou_keyword_positions import PositionClient, arguments as position_arguments, adapt
            params = position_arguments(configuration, page.cursor)
        selected_client = PositionClient if xiyou and client_type is KeywordClient else client_type
        with selected_client() as client:
            reserve_attempt(engine, owner, 'research', identifier)
            result = sanitize(client.call(('get_asin_keywords_monthly' if configuration['data_range'] == 'MONTH' else 'get_asin_keywords') if xiyou else TOOL, params))
        if xiyou:
            result = adapt(result, configuration, page.cursor)
        normalize(result, configuration['asin'])
        if params.get('month') and result.get('dataMonth') != params['month']:
            raise ResearchError('来源返回的归档月与请求不一致，未混入当前快照；结果及扣费请核对服务商。', uncertain=True)
        if result['page'].get('hasMore'):
            cursor = result['page'].get('nextCursor')
            if type(cursor) is not int or cursor <= page.cursor:
                raise ResearchError('来源分页信息异常，已保留返回结果和扣费信息；请核对服务商。', uncertain=True)
        status, error = 'succeeded', ''
    except QuotaExceeded as exc:
        status, error = 'failed', str(exc)
    except ResearchError as exc:
        status, error = ('unknown' if exc.uncertain else 'failed'), exc.message
    except Exception:
        status, error = 'unknown', '查询中断，结果及扣费待确认；不会自动重发。'
    with Session(engine) as session:
        page = session.get(KeywordPage, identifier)
        page.status, page.error, page.updated_at = status, error, now()
        page.result = json.dumps(result if isinstance(result, dict) else {}, ensure_ascii=False)
        if status != 'unknown': page.active_key = None
        session.commit()
    return True


class KeywordWorker:
    def __init__(self, engine):
        self.engine, self.stop_event = engine, threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name='keyword-rankings')

    def start(self):
        from app.keyword_trends import recover_trends
        from sqlalchemy import inspect
        if inspect(self.engine).has_table('keyword_trends'): recover_trends(self.engine)
        with Session(self.engine) as session:
            session.execute(update(KeywordPage).where(KeywordPage.status == 'running').values(status='unknown',
                error='服务重启中断了查询，结果及扣费待确认；不会自动重发。', updated_at=now()))
            session.commit()
        self.thread.start()

    def run(self):
        from app.keyword_trends import process_trend_one
        from sqlalchemy import inspect
        has_trends = inspect(self.engine).has_table('keyword_trends')
        while not self.stop_event.is_set():
            try: worked = process_keyword_one(self.engine)
            except Exception: worked = False
            if has_trends and not self.stop_event.is_set():
                try: worked = process_trend_one(self.engine) or worked
                except Exception: pass
            self.stop_event.wait(.5 if worked else 2)

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=2)


def build_keyword_router(engine):
    router = APIRouter(prefix='/api/keyword-rankings', tags=['keyword-rankings'])

    def actor(request):
        if engine is None: raise HTTPException(503, '关键词查询需要数据库。')
        return (request.state.user or {}).get('id', 'local')

    def get_snapshot(session, identifier, owner, edit=False):
        row = session.get(KeywordSnapshot, str(identifier))
        if row is None or (edit and row.owner_id != owner):
            raise HTTPException(404, '查询记录不存在或无权访问。')
        return row

    def enqueue(session, row, owner, rid, cursor, active_key):
        if not shared_key(): raise HTTPException(409, '团队公共卖家精灵 MCP 尚未配置，请联系管理员。')
        page = KeywordPage(id=str(uuid4()), snapshot_id=row.id, owner_id=owner, request_id=str(rid), cursor=cursor,
            active_key=active_key, status='queued', result='{}', error='', created_at=now(), updated_at=now())
        session.add(page)
        try: session.commit()
        except IntegrityError:
            session.rollback()
            duplicate = session.scalar(select(KeywordPage).where((KeywordPage.request_id == str(rid)) | (KeywordPage.active_key == active_key)))
            if duplicate and duplicate.owner_id == owner and duplicate.cursor == cursor:
                return snapshot_view(session, session.get(KeywordSnapshot, duplicate.snapshot_id), owner) | {'cache_hit': True}
            raise HTTPException(409, '重复请求，请刷新记录。')
        return snapshot_view(session, row, owner) | {'cache_hit': False}

    @router.get('/services')
    def services(request: Request):
        actor(request)
        from app.market_insights import xiyou_key
        return {'configured': bool(xiyou_key()), 'xiyou_configured': bool(xiyou_key()), 'provider': 'xiyou', 'page_size': PAGE_SIZE, 'max_results': 3000}

    @router.get('/record-owners')
    def owners(request: Request):
        from app.research_records import record_owners
        actor(request)
        with Session(engine) as session:
            return record_owners(session, select(KeywordSnapshot.owner_id))

    @router.get('/snapshots')
    def snapshots(request: Request, scope: Literal['mine', 'team'] = 'mine', offset: int = Query(0, ge=0), owner_id: str = ''):
        owner = actor(request)
        with Session(engine) as session:
            query = select(KeywordSnapshot)
            if scope == 'mine':
                query = query.where(KeywordSnapshot.owner_id == owner)
            elif owner_id:
                query = query.where(KeywordSnapshot.owner_id == owner_id)
            rows = list(session.scalars(query.order_by(KeywordSnapshot.created_at.desc(), KeywordSnapshot.id).offset(offset).limit(31)))
            return {'items': [snapshot_view(session, row, owner, False) for row in rows[:30]], 'has_more': len(rows) > 30}

    @router.post('/queries', status_code=202)
    def submit(body: Submission, request: Request):
        owner = actor(request)
        if not body.accept_cost: raise HTTPException(422, '请先确认查询可能消耗团队 MCP 额度。')
        parameters = body.model_dump(include=set(Parameters.model_fields))
        signature = digest(parameters)
        with Session(engine) as session:
            duplicate = session.scalar(select(KeywordPage).where(KeywordPage.request_id == str(body.request_id)))
            if duplicate:
                row = get_snapshot(session, duplicate.snapshot_id, owner, True)
                if duplicate.cursor != 0 or row.signature != signature: raise HTTPException(409, '请求编号已用于其他查询。')
                return snapshot_view(session, row, owner) | {'cache_hit': True}
            active_key = digest([owner, signature, 'first'])
            active = session.scalar(select(KeywordPage).where(KeywordPage.active_key == active_key))
            if active:
                return snapshot_view(session, session.get(KeywordSnapshot, active.snapshot_id), owner) | {'cache_hit': True}
            if not body.refresh:
                cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
                candidates = session.scalars(select(KeywordSnapshot).where(KeywordSnapshot.owner_id == owner,
                    KeywordSnapshot.signature == signature, KeywordSnapshot.created_at >= cutoff).order_by(KeywordSnapshot.created_at.desc()))
                for row in candidates:
                    if any(p.cursor == 0 and p.status == 'succeeded' for p in pages_for(session, row.id)):
                        return snapshot_view(session, row, owner) | {'cache_hit': True}
            user = request.state.user or {}
            row = KeywordSnapshot(id=str(uuid4()), owner_id=owner, author=user.get('display_name') or user.get('username', '本地用户'),
                signature=signature, parameters=json.dumps(parameters), shared=True, created_at=now())
            session.add(row)
            return enqueue(session, row, owner, body.request_id, 0, active_key)

    @router.get('/snapshots/{identifier}')
    def detail(identifier: UUID, request: Request):
        owner = actor(request)
        with Session(engine) as session:
            return snapshot_view(session, get_snapshot(session, identifier, owner), owner)

    @router.post('/snapshots/{identifier}/pages', status_code=202)
    def more(identifier: UUID, body: PageInput, request: Request):
        owner = actor(request)
        if not body.accept_cost: raise HTTPException(422, '加载更多也可能消耗团队额度，请先确认。')
        with Session(engine) as session:
            row = get_snapshot(session, identifier, owner, True)
            duplicate = session.scalar(select(KeywordPage).where(KeywordPage.request_id == str(body.request_id)))
            if duplicate and (duplicate.snapshot_id != row.id or duplicate.cursor != body.cursor):
                raise HTTPException(409, '请求编号已用于其他查询。')
            pages = pages_for(session, row.id)
            if duplicate or any(p.cursor == body.cursor and p.status in ('queued', 'running', 'unknown', 'succeeded') for p in pages):
                return snapshot_view(session, row, owner) | {'cache_hit': True}
            view = snapshot_view(session, row, owner)
            if body.cursor != view['next_cursor'] or view['status'] in ('queued', 'running', 'unknown'):
                raise HTTPException(409, '请按已返回的下一页顺序加载。')
            return enqueue(session, row, owner, body.request_id, body.cursor, digest([row.id, body.cursor]))

    @router.put('/snapshots/{identifier}/sharing')
    def sharing(identifier: UUID, body: SharingInput, request: Request):
        owner = actor(request)
        with Session(engine) as session:
            row = get_snapshot(session, identifier, owner, True)
            if not body.shared:
                raise HTTPException(409, '关键词查询记录自动共享给团队，不能取消共享。')
            row.shared = True
            session.commit()
            return snapshot_view(session, row, owner)

    @router.post('/pages/{identifier}/resolve')
    def resolve(identifier: UUID, body: ResolveInput, request: Request):
        owner = actor(request)
        with Session(engine) as session:
            page = session.get(KeywordPage, str(identifier))
            if page is None or page.owner_id != owner: raise HTTPException(404, '查询记录不存在。')
            if page.status != 'unknown': raise HTTPException(409, '仅待确认请求需要人工核对。')
            page.status, page.active_key = 'failed', None
            page.error, page.updated_at = '用户已核对服务商记录并解除保护；历史扣费以服务商为准。', now()
            session.commit()
            return snapshot_view(session, session.get(KeywordSnapshot, page.snapshot_id), owner)

    @router.get('/snapshots/{identifier}/compare/{baseline}')
    def compare(identifier: UUID, baseline: UUID, request: Request):
        owner = actor(request)
        with Session(engine) as session:
            current = snapshot_view(session, get_snapshot(session, identifier, owner), owner)
            previous = snapshot_view(session, get_snapshot(session, baseline, owner), owner)
            return comparison(current, previous)

    @router.get('/snapshots/{identifier}/export')
    def export(identifier: UUID, request: Request, results_per_page: int = Query(default=48, ge=1, le=200)):
        owner = actor(request)
        with Session(engine) as session:
            view = snapshot_view(session, get_snapshot(session, identifier, owner), owner)
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(['站点', 'ASIN', '数据范围', '实际归档月', '关键词', '自然排名', '广告排名', '月搜索量估算', '流量占比', '类型', '关键词快照更新时间（非自然排名采集时间）', '广告排名更新时间', '查询创建时间', '数据来源', '自然位置（来源实际坐标）', '自然排名采集时间', '广告位置（来源实际坐标）', '响应生成时间（非排名采集时间）', '关键词中文', '总流量得分', '自然流量得分', '广告流量得分', '总获流率（小数）', '自然获流率（小数）', '广告获流率（小数）', '流量环比（小数）', '来源异动'])
        def safe(value):
            text = '' if value is None else str(value)
            return "'" + text if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else text
        def positions(item, ads=False):
            values = []
            for position in item.get('positions', []):
                if position['type'] not in (('sp', 'sb', 'sbv', 'sor') if ads else ('or', 'ac', 'oor')):
                    continue
                page, index = position.get('page'), position.get('index')
                coordinate = f'P{page}-{index}' if page and index else f'第{page}页·页内位置未提供' if page else '位置未提供'
                values.append(f"{position['type'].upper()} {coordinate} [{position.get('observed_at') or '采集时间未提供'}]")
            return ' | '.join(values) or '来源未提供'
        for item in view['items']:
            writer.writerow([safe(v) for v in [view['marketplace'], view['asin'], view['data_range'], view['data_month'],
                item['keyword'], item['natural_rank'], item['ad_rank'], item['search_volume'], item['traffic_share'],
                '|'.join(item['traffic_types']), item['updated_at'], item['ad_rank_at'], view['created_at'],
                view['provider'], positions(item), item.get('natural_rank_at'), positions(item, True), view['source_time'],
                *[item.get(key) for key in ('keyword_zh','traffic_score','organic_score','advertising_score','acquisition_rate',
                    'organic_acquisition_rate','advertising_acquisition_rate','traffic_growth','source_state')]]])
        return Response(content='\ufeff' + output.getvalue(), media_type='text/csv; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename="keywords-{view["marketplace"]}-{view["asin"]}.csv"'})

    return router
