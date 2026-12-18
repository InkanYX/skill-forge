"""Private competitor monitoring and persistent daily collection jobs."""
from alembic import op
import sqlalchemy as sa

revision='0037_competitor_monitor'
down_revision='0036_category_research'
branch_labels=None
depends_on=None


def common():
    return [sa.Column('id',sa.String(36),primary_key=True),sa.Column('owner_id',sa.String(36),nullable=True)]


def upgrade():
    op.create_table('monitor_targets',*common(),
        sa.Column('title',sa.String(120),nullable=False),sa.Column('platform',sa.String(16),nullable=False),
        sa.Column('item_id',sa.String(40),nullable=False),sa.Column('url',sa.String(1600),nullable=False),
        sa.Column('settings',sa.Text(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('enabled',sa.Boolean(),nullable=False),sa.Column('archived',sa.Boolean(),nullable=False),
        sa.Column('next_due',sa.Float(),nullable=False),sa.Column('created_at',sa.String(40),nullable=False),sa.Column('updated_at',sa.String(40),nullable=False))
    op.create_table('monitor_references',*common(),
        sa.Column('target_id',sa.String(36),nullable=False),sa.Column('name',sa.String(200),nullable=False),
        sa.Column('digest',sa.String(64),nullable=False),sa.Column('media_type',sa.String(40),nullable=False),
        sa.Column('size',sa.Integer(),nullable=False),sa.Column('archived',sa.Boolean(),nullable=False),sa.Column('created_at',sa.String(40),nullable=False))
    op.create_table('monitor_runs',*common(),
        sa.Column('target_id',sa.String(36),nullable=False),sa.Column('request_key',sa.String(180),nullable=False,unique=True),
        sa.Column('active_key',sa.String(36),nullable=True,unique=True),sa.Column('trigger',sa.String(16),nullable=False),
        sa.Column('business_date',sa.String(10),nullable=False),sa.Column('missed_dates',sa.Text(),nullable=False),
        sa.Column('snapshot',sa.Text(),nullable=False),sa.Column('status',sa.String(32),nullable=False),
        sa.Column('observation',sa.Text(),nullable=False),sa.Column('result',sa.Text(),nullable=False),
        sa.Column('attempts',sa.Text(),nullable=False),sa.Column('error',sa.Text(),nullable=False),
        sa.Column('next_attempt',sa.Float(),nullable=False),sa.Column('lease_until',sa.Float(),nullable=True),
        sa.Column('created_at',sa.String(40),nullable=False),sa.Column('updated_at',sa.String(40),nullable=False))
    op.create_table('monitor_events',*common(),
        sa.Column('target_id',sa.String(36),nullable=False),sa.Column('event_key',sa.String(240),nullable=False,unique=True),
        sa.Column('kind',sa.String(32),nullable=False),sa.Column('summary',sa.String(500),nullable=False),
        sa.Column('first_run_id',sa.String(36),nullable=False),sa.Column('last_run_id',sa.String(36),nullable=False),
        sa.Column('first_seen',sa.String(40),nullable=False),sa.Column('last_seen',sa.String(40),nullable=False),
        sa.Column('unread',sa.Boolean(),nullable=False),sa.Column('handling',sa.String(20),nullable=False),
        sa.Column('review',sa.String(32),nullable=False),sa.Column('notes',sa.Text(),nullable=False),sa.Column('history',sa.Text(),nullable=False))
    op.create_table('monitor_audits',*common(),sa.Column('target_id',sa.String(36),nullable=False),
        sa.Column('action',sa.String(32),nullable=False),sa.Column('detail',sa.Text(),nullable=False),sa.Column('created_at',sa.String(40),nullable=False))
    for table,columns in {'monitor_targets':['owner_id','next_due'],'monitor_references':['owner_id','target_id'],
        'monitor_runs':['owner_id','target_id','status'],'monitor_events':['owner_id','target_id'],'monitor_audits':['owner_id','target_id']}.items():
        for column in columns: op.create_index('ix_'+table+'_'+column,table,[column])


def downgrade():
    for table in ('monitor_audits','monitor_events','monitor_runs','monitor_references','monitor_targets'): op.drop_table(table)
