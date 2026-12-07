"""Personal reusable sales comparison scopes."""
from alembic import op
import sqlalchemy as sa

revision = '0035_sales_comparison_presets'
down_revision = '0034_inbound_events'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('sales_comparison_presets',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('owner_id',sa.String(80),nullable=False),
        sa.Column('name',sa.String(120),nullable=False),
        sa.Column('settings',sa.Text(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False))
    op.create_index('ix_sales_comparison_presets_owner_id','sales_comparison_presets',['owner_id'])


def downgrade():
    op.drop_table('sales_comparison_presets')
