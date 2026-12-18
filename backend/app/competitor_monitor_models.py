"""Private competitor watches and immutable, versioned collection history."""
from sqlalchemy import Boolean, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base, OwnedRecord


class MonitorDiscovery(OwnedRecord, Base):
    __tablename__ = 'monitor_discoveries'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), index=True, default='queued')
    active_owner: Mapped[str | None] = mapped_column(String(36), unique=True, nullable=True)
    settings: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text, default='{}')
    control: Mapped[str] = mapped_column(Text, default='{}')
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class MonitorTarget(OwnedRecord, Base):
    __tablename__ = 'monitor_targets'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str] = mapped_column(String(16))
    item_id: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(String(1600))
    settings: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    next_due: Mapped[float] = mapped_column(Float, index=True)
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class MonitorReference(OwnedRecord, Base):
    __tablename__ = 'monitor_references'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    name: Mapped[str] = mapped_column(String(200))
    digest: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column()
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(40))


class MonitorRun(OwnedRecord, Base):
    __tablename__ = 'monitor_runs'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    request_key: Mapped[str] = mapped_column(String(180), unique=True)
    active_key: Mapped[str | None] = mapped_column(String(36), unique=True, nullable=True)
    trigger: Mapped[str] = mapped_column(String(16))
    business_date: Mapped[str] = mapped_column(String(10))
    missed_dates: Mapped[str] = mapped_column(Text, default='[]')
    snapshot: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True, default='queued')
    observation: Mapped[str] = mapped_column(Text, default='{}')
    result: Mapped[str] = mapped_column(Text, default='{}')
    attempts: Mapped[str] = mapped_column(Text, default='[]')
    error: Mapped[str] = mapped_column(Text, default='')
    next_attempt: Mapped[float] = mapped_column(Float, default=0)
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class MonitorEvent(OwnedRecord, Base):
    __tablename__ = 'monitor_events'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    event_key: Mapped[str] = mapped_column(String(240), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(String(500))
    first_run_id: Mapped[str] = mapped_column(String(36))
    last_run_id: Mapped[str] = mapped_column(String(36))
    first_seen: Mapped[str] = mapped_column(String(40))
    last_seen: Mapped[str] = mapped_column(String(40))
    unread: Mapped[bool] = mapped_column(Boolean, default=True)
    handling: Mapped[str] = mapped_column(String(20), default='open')
    review: Mapped[str] = mapped_column(String(32), default='pending')
    notes: Mapped[str] = mapped_column(Text, default='')
    history: Mapped[str] = mapped_column(Text, default='[]')


class MonitorAudit(OwnedRecord, Base):
    __tablename__ = 'monitor_audits'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))


class MonitorMailPreference(OwnedRecord, Base):
    __tablename__ = 'monitor_mail_preferences'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), default='')
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    kinds: Mapped[str] = mapped_column(Text, default='[]')


class MonitorMail(OwnedRecord, Base):
    __tablename__ = 'monitor_mail_outbox'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    delivery_key: Mapped[str] = mapped_column(String(180), unique=True)
    event_id: Mapped[str] = mapped_column(String(36))
    recipient: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), index=True, default='queued')
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt: Mapped[float] = mapped_column(Float, default=0)
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str] = mapped_column(String(300), default='')
    created_at: Mapped[str] = mapped_column(String(40))
    sent_at: Mapped[str] = mapped_column(String(40), default='')
