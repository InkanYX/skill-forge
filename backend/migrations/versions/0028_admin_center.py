"""Administrator policy, moderation, encrypted shared credentials and audit."""
from alembic import op
import sqlalchemy as sa

revision = '0028_admin_center'
down_revision = '0027_market_insights'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('admin_settings', sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('content', sa.Text(), nullable=False), sa.Column('revision', sa.Integer(), nullable=False))
    op.create_table('admin_audit', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('actor_id', sa.String(36), nullable=False), sa.Column('action', sa.String(64), nullable=False),
        sa.Column('target', sa.String(100), nullable=False), sa.Column('detail', sa.Text(), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False))
    op.create_index('ix_admin_audit_created_at', 'admin_audit', ['created_at'])
    op.create_table('admin_usage', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.String(64), nullable=False), sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('source_id', sa.String(100), nullable=False), sa.Column('day', sa.String(10), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False))
    op.create_index('ix_admin_usage_owner_id', 'admin_usage', ['owner_id'])
    op.create_index('ix_admin_usage_day', 'admin_usage', ['day'])
    op.create_table('admin_moderation', sa.Column('id', sa.String(100), primary_key=True),
        sa.Column('hidden', sa.Boolean(), nullable=False), sa.Column('reason', sa.String(300), nullable=False))
    op.create_table('admin_integrations', sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('encrypted_key', sa.Text(), nullable=False), sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False))


def downgrade():
    for name in ('admin_integrations', 'admin_moderation', 'admin_usage', 'admin_audit', 'admin_settings'):
        op.drop_table(name)
