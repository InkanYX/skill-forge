"""Personal keyword collections."""
from alembic import op
import sqlalchemy as sa

revision = '0042_historical_word_lists'
down_revision = '0041_historical_ads_dedup'
branch_labels = depends_on = None


def upgrade():
    op.create_table('historical_word_lists',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('owner_id',sa.String(80),nullable=False,index=True),
        sa.Column('name',sa.String(100),nullable=False),
        sa.Column('currency',sa.String(3),nullable=False),
        sa.Column('words',sa.Text(),nullable=False),
        sa.Column('preset',sa.Text(),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False))


def downgrade():
    op.drop_table('historical_word_lists')
