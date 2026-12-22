"""Independent, large-file historical advertising imports."""
from alembic import op
import sqlalchemy as sa

revision='0040_historical_ads'
down_revision='0039_monitor_discovery'
branch_labels=depends_on=None


def upgrade():
    op.create_table('historical_ad_imports',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('owner_id',sa.String(80),nullable=False),
        sa.Column('filename',sa.String(255),nullable=False),
        sa.Column('kind',sa.String(16),nullable=False),
        sa.Column('size',sa.BigInteger(),nullable=False),sa.Column('received',sa.BigInteger(),nullable=False),
        sa.Column('status',sa.String(20),nullable=False),sa.Column('file_hash',sa.String(64),nullable=False),
        sa.Column('rows',sa.Integer(),nullable=False),sa.Column('rejected',sa.Integer(),nullable=False),
        sa.Column('settings',sa.Text(),nullable=False),sa.Column('summary',sa.Text(),nullable=False),sa.Column('error',sa.Text(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False),sa.Column('updated_at',sa.String(40),nullable=False))
    for name in ('owner_id','status','file_hash'):op.create_index('ix_historical_ad_imports_'+name,'historical_ad_imports',[name])
    op.create_table('historical_ad_facts',
        sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),sa.Column('import_id',sa.String(36),nullable=False),
        sa.Column('row_number',sa.Integer(),nullable=False),sa.Column('start',sa.String(10),nullable=False),sa.Column('end',sa.String(10),nullable=False),
        *[sa.Column(k,sa.String(n),nullable=False) for k,n in [('account',120),('account_name',255),('marketplace',24),('currency',8),
            ('campaign_id',100),('campaign',1000),('ad_group_id',100),('ad_group',1000),('portfolio',1000),
            ('term',1000),('term_key',1000),('term_kind',16),('asin',20),('seller_sku',255)]],
        sa.Column('impressions',sa.BigInteger(),nullable=False),sa.Column('clicks',sa.BigInteger(),nullable=False),
        *[sa.Column(k,sa.Numeric(24,6),nullable=False) for k in ('spend','purchases','sales')],
        sa.Column('units',sa.Numeric(24,6),nullable=True),sa.Column('details',sa.Text(),nullable=False))
    op.create_index('ix_historical_ad_facts_import_id','historical_ad_facts',['import_id'])
    op.create_index('ix_haf_batch_period','historical_ad_facts',['import_id','start','end'])
    op.create_index('ix_haf_batch_search','historical_ad_facts',['import_id','term_kind'])
    op.create_table('historical_ad_relations',
        sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),sa.Column('import_id',sa.String(36),nullable=False),
        *[sa.Column(k,sa.String(n),nullable=False) for k,n in [('account',120),('marketplace',24),('asin',20),('seller_sku',255),
            ('spu',100),('product_name',1000),('category',255),('start',10),('end',10)]],sa.Column('details',sa.Text(),nullable=False))
    op.create_index('ix_historical_ad_relations_import_id','historical_ad_relations',['import_id'])
    op.create_index('ix_har_identity','historical_ad_relations',['import_id','account','marketplace','asin','seller_sku'])


def downgrade():
    for name in ('historical_ad_relations','historical_ad_facts','historical_ad_imports'):op.drop_table(name)
