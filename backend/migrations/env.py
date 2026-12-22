from alembic import context

from app.database import Base, database_url, make_engine
from app import market_insights  # Register market tables in migration metadata.
from app import keyword_rankings  # Register keyword snapshot tables.
from app import keyword_trends  # Register keyword history and observed events.
from app import material_registry  # Register team material master data.
from app import sales_analysis  # Register versioned sales report tables.
from app import historical_ads_models  # Independent historical advertising library.
from app import inbound_events  # Register authenticated integration inbox.
from app import category_research  # Category evidence and product adaptation.
from app import competitor_monitor_models  # Scheduled competitor price/image monitoring.

target_metadata = Base.metadata


def run_migrations():
    url = context.config.attributes.get("database_url") or database_url()
    if not url:
        raise RuntimeError("请先配置 DATABASE_URL。")
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        engine = make_engine(url)
        try:
            with engine.connect() as connection:
                context.configure(connection=connection, target_metadata=target_metadata)
                with context.begin_transaction():
                    context.run_migrations()
        finally:
            engine.dispose()


run_migrations()
