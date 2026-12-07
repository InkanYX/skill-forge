"""Private keyword history and reusable observed listing events."""
from alembic import op
import sqlalchemy as sa

revision = '0030_keyword_trends'
down_revision = '0029_keyword_rankings'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('keyword_trends',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('snapshot_id', sa.String(36), nullable=False),
        sa.Column('owner_id', sa.String(36), nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('signature', sa.String(64), nullable=False),
        sa.Column('active_key', sa.String(64), unique=True),
        sa.Column('parameters', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('result', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False),
        sa.Column('updated_at', sa.String(40), nullable=False))
    for key in ('snapshot_id', 'owner_id', 'signature', 'status'):
        op.create_index('ix_keyword_trends_' + key, 'keyword_trends', [key])


def downgrade():
    op.drop_table('keyword_trends')
