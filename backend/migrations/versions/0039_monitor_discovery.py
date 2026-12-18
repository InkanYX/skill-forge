"""Private, persistent Walmart brand discovery jobs."""
from alembic import op
import sqlalchemy as sa

revision = '0039_monitor_discovery'
down_revision = '0038_monitor_notifications'
branch_labels = depends_on = None


def upgrade():
    op.create_table('monitor_discoveries',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.String(36)),
        sa.Column('status', sa.String(32), nullable=False),
        sa.Column('active_owner', sa.String(36), unique=True),
        sa.Column('settings', sa.Text(), nullable=False),
        sa.Column('result', sa.Text(), nullable=False),
        sa.Column('control', sa.Text(), nullable=False),
        sa.Column('lease_until', sa.Float()),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False),
        sa.Column('updated_at', sa.String(40), nullable=False))
    op.create_index('ix_monitor_discoveries_owner_id', 'monitor_discoveries', ['owner_id'])
    op.create_index('ix_monitor_discoveries_status', 'monitor_discoveries', ['status'])


def downgrade():
    op.drop_table('monitor_discoveries')
