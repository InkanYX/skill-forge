"""Authenticated machine-to-machine JSON inbox. Receiving never executes content."""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database import Base

RECEIVER_PATH = '/api/integrations/saiwei/events'
MAX_BODY = 1024 * 1024


class InboundEvent(Base):
    __tablename__ = 'inbound_events'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True)
    event_type: Mapped[str] = mapped_column(String(80))
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    received_at: Mapped[str] = mapped_column(String(40))


class EventInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    event_id: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.:-]+$')
    event_type: str = Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_.:-]+$')
    data: dict


def reject_constant(value):
    raise ValueError('Non-finite number')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON property')
        result[key] = value
    return result


def projection(row):
    return {'receipt_id': row.id, 'event_id': row.event_id, 'event_type': row.event_type,
            'received_at': row.received_at, 'status': 'received'}


def build_inbound_router(engine):
    router = APIRouter(tags=['inbound-json'])

    @router.post(RECEIVER_PATH)
    async def receive(request: Request):
        # Uvicorn only trusts forwarding headers from the loopback reverse proxy.
        if request.url.scheme != 'https':
            raise HTTPException(426, '此接口仅允许 HTTPS。')
        token_path = os.environ.get('SKILL_FORGE_INBOUND_TOKEN_FILE', '')
        try:
            expected = Path(token_path).read_text(encoding='ascii').strip() if token_path else ''
        except (OSError, UnicodeError):
            expected = ''
        if len(expected) < 43 or engine is None:
            raise HTTPException(503, 'JSON 接收服务尚未配置。')
        authorization = request.headers.get('authorization', '')
        candidate = authorization[7:] if authorization.startswith('Bearer ') else ''
        if not hmac.compare_digest(candidate.encode('utf-8'), expected.encode('ascii')):
            raise HTTPException(401, '接收密钥无效。', headers={'WWW-Authenticate': 'Bearer'})
        if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
            raise HTTPException(415, '请使用 application/json。')
        if request.headers.get('content-encoding', 'identity').lower() != 'identity':
            raise HTTPException(415, '请发送未压缩的 JSON。')
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY:
                raise HTTPException(413, 'JSON 请求不能超过 1 MB。')
            raw.extend(chunk)
        try:
            parsed = json.loads(raw.decode('utf-8'), parse_constant=reject_constant, object_pairs_hook=unique_object)
            body = EventInput.model_validate(parsed)
            payload = json.dumps(body.model_dump(), ensure_ascii=False, sort_keys=True,
                                 separators=(',', ':'), allow_nan=False)
            digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
        except (ValueError, UnicodeError, RecursionError, ValidationError):
            raise HTTPException(422, 'JSON 格式无效；需要 event_id、event_type 和对象类型的 data。') from None
        with Session(engine) as session:
            row = InboundEvent(id=str(uuid4()), event_id=body.event_id, event_type=body.event_type,
                               digest=digest, payload=payload, received_at=datetime.now(timezone.utc).isoformat())
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(select(InboundEvent).where(InboundEvent.event_id == body.event_id))
                if existing is None:
                    raise
                if existing.digest != digest:
                    raise HTTPException(409, 'event_id 已存在且内容不同，请为新数据使用新的 event_id。') from None
                return JSONResponse({**projection(existing), 'duplicate': True}, headers={'Cache-Control': 'no-store'})
            return JSONResponse({**projection(row), 'duplicate': False}, status_code=201,
                                headers={'Cache-Control': 'no-store'})

    def admin(request):
        user = getattr(request.state, 'user', None)
        if not user or user.get('role') != 'admin':
            raise HTTPException(403, '仅管理员可查看接收记录。')
        if engine is None:
            raise HTTPException(503, '数据库不可用。')

    @router.get('/api/integrations/saiwei/receipts')
    def receipts(request: Request, limit: int = Query(default=50, ge=1, le=100),
                 offset: int = Query(default=0, ge=0)):
        admin(request)
        with Session(engine) as session:
            rows = session.scalars(select(InboundEvent).order_by(InboundEvent.received_at.desc(), InboundEvent.id)
                                   .limit(limit).offset(offset))
            return JSONResponse({'items': [projection(row) for row in rows]}, headers={'Cache-Control': 'no-store'})

    @router.get('/api/integrations/saiwei/receipts/{receipt_id}')
    def receipt(receipt_id: str, request: Request):
        admin(request)
        with Session(engine) as session:
            row = session.get(InboundEvent, receipt_id)
            if row is None:
                raise HTTPException(404, '接收记录不存在。')
            return JSONResponse({**projection(row), 'event': json.loads(row.payload)}, headers={'Cache-Control': 'no-store'})

    return router
