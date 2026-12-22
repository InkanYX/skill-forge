"""Auditable historical advertising deduplication; preserve every source row."""
from alembic import op
import sqlalchemy as sa

revision = '0041_historical_ads_dedup'
down_revision = '0040_historical_ads'
branch_labels = depends_on = None


def upgrade():
    op.add_column('historical_ad_facts', sa.Column('dedup_status', sa.String(20), nullable=False,
                                                server_default='unreviewed'))
    op.add_column('historical_ad_facts', sa.Column('dedup_reference', sa.Integer(), nullable=True))
    op.create_index('ix_haf_batch_row', 'historical_ad_facts', ['import_id', 'row_number'])


def downgrade():
    op.drop_index('ix_haf_batch_row', table_name='historical_ad_facts')
    op.drop_column('historical_ad_facts', 'dedup_reference')
    op.drop_column('historical_ad_facts', 'dedup_status')
