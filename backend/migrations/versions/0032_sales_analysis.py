"""Versioned source reports and attributed sales facts."""
from alembic import op
import sqlalchemy as sa

revision = '0032_sales_analysis'
down_revision = '0031_material_registry'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('sales_reports',
        sa.Column('id',sa.String(36),primary_key=True),
        *[sa.Column(k,sa.String(n),nullable=False) for k,n in (
            ('owner_id',80),('author',80),('filename',255),('file_hash',64),('status',20),('kind',20),
            ('account',80),('marketplace',20),('currency',8),('start',10),('end',10),('family',64),
            ('created_at',40),('committed_at',40))],
        sa.Column('shared',sa.Boolean(),nullable=False),sa.Column('archived',sa.Boolean(),nullable=False),
        *[sa.Column(k,sa.Text(),nullable=False) for k in ('payload','metadata_json','report')])
    op.create_table('sales_facts',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('import_id',sa.String(36),nullable=False),sa.Column('identity',sa.String(64),nullable=False),
        sa.Column('start',sa.String(10),nullable=False),sa.Column('end',sa.String(10),nullable=False),
        sa.Column('row_number',sa.Integer(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
        *[sa.Column(k,sa.Text(),nullable=False) for k in ('content','metrics','attribution','audit')])
    for table,keys in [('sales_reports',('owner_id','file_hash','status','family')),('sales_facts',('import_id','identity','start'))]:
        for key in keys:op.create_index('ix_'+table+'_'+key,table,[key])


def downgrade():
    op.drop_table('sales_facts')
    op.drop_table('sales_reports')
