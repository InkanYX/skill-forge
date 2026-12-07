"""Private keyword snapshots and durable metered pages."""
from alembic import op
import sqlalchemy as sa

revision = '0029_keyword_rankings'
down_revision = '0028_admin_center'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('keyword_snapshots', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.String(36), nullable=False), sa.Column('author', sa.String(80), nullable=False),
        sa.Column('signature', sa.String(64), nullable=False), sa.Column('parameters', sa.Text(), nullable=False),
        sa.Column('shared', sa.Boolean(), nullable=False), sa.Column('created_at', sa.String(40), nullable=False))
    for key in ('owner_id', 'signature'):
        op.create_index('ix_keyword_snapshots_' + key, 'keyword_snapshots', [key])
    op.create_table('keyword_pages', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('snapshot_id', sa.String(36), nullable=False), sa.Column('owner_id', sa.String(36), nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('active_key', sa.String(64), unique=True), sa.Column('cursor', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False), sa.Column('result', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False), sa.Column('created_at', sa.String(40), nullable=False),
        sa.Column('updated_at', sa.String(40), nullable=False))
    for key in ('snapshot_id', 'owner_id', 'status'):
        op.create_index('ix_keyword_pages_' + key, 'keyword_pages', [key])


def downgrade():
    op.drop_table('keyword_pages')
    op.drop_table('keyword_snapshots')
