"""Durable JSON inbox for the Saiwei integration."""
from alembic import op
import sqlalchemy as sa

revision = '0034_inbound_events'
down_revision = '0033_persistent_model_keys'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('inbound_events',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('event_id', sa.String(128), nullable=False, unique=True),
        sa.Column('event_type', sa.String(80), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('received_at', sa.String(40), nullable=False))


def downgrade():
    op.drop_table('inbound_events')
