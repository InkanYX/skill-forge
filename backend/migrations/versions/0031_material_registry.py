"""Team material registry and traceable source imports."""
from alembic import op
import sqlalchemy as sa

revision = '0031_material_registry'
down_revision = '0030_keyword_trends'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('material_records',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('kind',sa.String(24),nullable=False),
        sa.Column('department',sa.String(80),nullable=False),sa.Column('content',sa.Text(),nullable=False),
        sa.Column('fingerprint',sa.String(64),unique=True,nullable=False),sa.Column('search_text',sa.Text(),nullable=False),
        sa.Column('identity_key',sa.String(64),unique=True,nullable=False),
        sa.Column('active',sa.Boolean(),nullable=False),sa.Column('deleted',sa.Boolean(),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False),sa.Column('source',sa.Text(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False),sa.Column('updated_at',sa.String(40),nullable=False))
    for field in ('kind','department'):
        op.create_index('ix_material_records_'+field,'material_records',[field])
    op.create_table('material_imports',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('filename',sa.String(255),nullable=False),sa.Column('file_hash',sa.String(64),nullable=False),
        sa.Column('actor',sa.String(80),nullable=False),sa.Column('status',sa.String(20),nullable=False),
        sa.Column('payload',sa.Text(),nullable=False),sa.Column('report',sa.Text(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False))
    op.create_index('ix_material_imports_file_hash','material_imports',['file_hash'])
    op.create_table('material_changes',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('record_id',sa.String(36),nullable=False),sa.Column('actor',sa.String(80),nullable=False),
        sa.Column('action',sa.String(24),nullable=False),sa.Column('before',sa.Text(),nullable=False),
        sa.Column('after',sa.Text(),nullable=False),sa.Column('created_at',sa.String(40),nullable=False))
    op.create_index('ix_material_changes_record_id','material_changes',['record_id'])


def downgrade():
    op.drop_table('material_changes')
    op.drop_table('material_imports')
    op.drop_table('material_records')
