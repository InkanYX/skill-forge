"""Category-first evidence research."""
from alembic import op
import sqlalchemy as sa

revision = '0036_category_research'
down_revision = '0035_sales_comparison_presets'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('category_studies',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.String(36), nullable=False),
        sa.Column('title', sa.String(120), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('action', sa.String(20), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False),
        sa.Column('updated_at', sa.String(40), nullable=False))
    op.create_index('ix_category_studies_owner_id', 'category_studies', ['owner_id'])
    op.create_index('ix_category_studies_status', 'category_studies', ['status'])


def downgrade():
    op.drop_table('category_studies')
