"""Durable dispatch policy. Quotas count reserved outbound attempts, not billing."""
import json
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import false, func, select, text, update
from sqlalchemy.orm import Session

from app.database import AdminSetting, AdminUsage, AdminModeration

DEFAULTS = {'global_concurrency': 6, 'account_concurrency': 2,
            'daily_images': 0, 'daily_research': 0, 'global_daily_images': 0,
            'global_daily_research': 0, 'accounts': {}}
MAX_WORKERS = 12


def now():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()


def policy(session):
    row = session.get(AdminSetting, 'policy')
    return {**DEFAULTS, **json.loads(row.content)} if row else dict(DEFAULTS)


def policy_lock(session):
    if session.get_bind().dialect.name == 'postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 0x534641444D494E})
    else:
        session.execute(update(AdminSetting).where(false()).values(revision=AdminSetting.revision))


class QuotaExceeded(Exception):
    pass


def reserve_attempt(engine, owner, kind, source):
    """Commit before I/O; interrupted reservations remain counted conservatively."""
    with Session(engine) as session, session.begin():
        policy_lock(session)
        config = policy(session)
        day = today()
        own = config['accounts'].get(owner or '', {})
        field = 'daily_images' if kind == 'image' else 'daily_research'
        total_limit = config['global_' + field]
        account_limit = own.get(field, config[field])
        base = select(func.count()).select_from(AdminUsage).where(AdminUsage.day == day, AdminUsage.kind == kind)
        if total_limit and session.scalar(base) >= total_limit:
            raise QuotaExceeded('团队今日调用次数已达上限，请联系管理员调整额度。')
        if account_limit and session.scalar(base.where(AdminUsage.owner_id == (owner or 'local'))) >= account_limit:
            raise QuotaExceeded('本账号今日调用次数已达上限，请联系管理员调整额度。')
        session.add(AdminUsage(id=str(uuid4()), owner_id=owner or 'local', kind=kind,
                               source_id=source, day=day, created_at=now()))


def visible_content(kind, column):
    hidden = select(AdminModeration.id).where(AdminModeration.hidden.is_(True))
    return (kind + ':' + column).not_in(hidden)
