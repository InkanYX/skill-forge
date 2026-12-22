"""Historical advertising has its own imports and product relations."""
from sqlalchemy import String, Text, Integer, BigInteger, Numeric, Index
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base

MAX_FILE = 1536 * 1024 * 1024
CHUNK_SIZE = 8 * 1024 * 1024


class HistoricalImport(Base):
    __tablename__ = 'historical_ad_imports'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(80), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16))
    size: Mapped[int] = mapped_column(BigInteger)
    received: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), index=True)
    file_hash: Mapped[str] = mapped_column(String(64), default='', index=True)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    settings: Mapped[str] = mapped_column(Text, default='{}')
    summary: Mapped[str] = mapped_column(Text, default='{}')
    error: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class HistoricalAdFact(Base):
    __tablename__ = 'historical_ad_facts'
    __table_args__ = (Index('ix_haf_batch_period', 'import_id', 'start', 'end'),
                     Index('ix_haf_batch_search', 'import_id', 'term_kind'),
                     Index('ix_haf_batch_row', 'import_id', 'row_number'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[str] = mapped_column(String(36), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    start: Mapped[str] = mapped_column(String(10))
    end: Mapped[str] = mapped_column(String(10))
    account: Mapped[str] = mapped_column(String(120))
    account_name: Mapped[str] = mapped_column(String(255))
    marketplace: Mapped[str] = mapped_column(String(24))
    currency: Mapped[str] = mapped_column(String(8))
    campaign_id: Mapped[str] = mapped_column(String(100))
    campaign: Mapped[str] = mapped_column(String(1000))
    ad_group_id: Mapped[str] = mapped_column(String(100))
    ad_group: Mapped[str] = mapped_column(String(1000))
    portfolio: Mapped[str] = mapped_column(String(1000))
    term: Mapped[str] = mapped_column(String(1000))
    term_key: Mapped[str] = mapped_column(String(1000))
    term_kind: Mapped[str] = mapped_column(String(16))
    asin: Mapped[str] = mapped_column(String(20))
    seller_sku: Mapped[str] = mapped_column(String(255))
    impressions: Mapped[int] = mapped_column(BigInteger)
    clicks: Mapped[int] = mapped_column(BigInteger)
    spend: Mapped[float] = mapped_column(Numeric(24, 6))
    purchases: Mapped[float] = mapped_column(Numeric(24, 6))
    sales: Mapped[float] = mapped_column(Numeric(24, 6))
    units: Mapped[float | None] = mapped_column(Numeric(24, 6), nullable=True)
    details: Mapped[str] = mapped_column(Text)
    dedup_status: Mapped[str] = mapped_column(String(20), default='unreviewed', server_default='unreviewed')
    dedup_reference: Mapped[int | None] = mapped_column(Integer, nullable=True)


class HistoricalWordList(Base):
    __tablename__ = 'historical_word_lists'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3))
    words: Mapped[str] = mapped_column(Text)
    preset: Mapped[str] = mapped_column(Text,default='')
    revision: Mapped[int] = mapped_column(Integer)


class WordMeta(Base):
    __tablename__='historical_word_meta'
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    shared:Mapped[int]=mapped_column(Integer,default=0)
    content:Mapped[str]=mapped_column(Text,default='{}')


class HistoricalRelation(Base):
    __tablename__ = 'historical_ad_relations'
    __table_args__ = (Index('ix_har_identity','import_id','account','marketplace','asin','seller_sku'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[str] = mapped_column(String(36), index=True)
    account: Mapped[str] = mapped_column(String(120))
    marketplace: Mapped[str] = mapped_column(String(24))
    asin: Mapped[str] = mapped_column(String(20))
    seller_sku: Mapped[str] = mapped_column(String(255))
    spu: Mapped[str] = mapped_column(String(100))
    product_name: Mapped[str] = mapped_column(String(1000))
    category: Mapped[str] = mapped_column(String(255))
    start: Mapped[str] = mapped_column(String(10))
    end: Mapped[str] = mapped_column(String(10))
    details: Mapped[str] = mapped_column(Text)
