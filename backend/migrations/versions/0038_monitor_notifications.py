"""Persistent private recipients and mail delivery records."""
from alembic import op
import sqlalchemy as sa

revision = '0038_monitor_notifications'
down_revision = '0037_competitor_monitor'
branch_labels = depends_on = None


def upgrade():
    op.create_table('monitor_mail_preferences',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('owner_id',sa.String(36)),
        sa.Column('email',sa.String(254),nullable=False),sa.Column('enabled',sa.Boolean(),nullable=False),sa.Column('kinds',sa.Text(),nullable=False))
    op.create_index('ix_monitor_mail_preferences_owner_id','monitor_mail_preferences',['owner_id'])
    op.create_table('monitor_mail_outbox',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('owner_id',sa.String(36)),
        sa.Column('delivery_key',sa.String(180),unique=True,nullable=False),sa.Column('event_id',sa.String(36),nullable=False),
        sa.Column('recipient',sa.String(254),nullable=False),sa.Column('subject',sa.String(200),nullable=False),
        sa.Column('body',sa.Text(),nullable=False),sa.Column('kind',sa.String(32),nullable=False),
        sa.Column('status',sa.String(20),nullable=False),sa.Column('attempts',sa.Integer(),nullable=False),
        sa.Column('next_attempt',sa.Float(),nullable=False),sa.Column('lease_until',sa.Float()),
        sa.Column('error',sa.String(300),nullable=False),sa.Column('created_at',sa.String(40),nullable=False),sa.Column('sent_at',sa.String(40),nullable=False))
    op.create_index('ix_monitor_mail_outbox_owner_id','monitor_mail_outbox',['owner_id'])
    op.create_index('ix_monitor_mail_outbox_status','monitor_mail_outbox',['status'])


def downgrade():
    op.drop_table('monitor_mail_outbox')
    op.drop_table('monitor_mail_preferences')
