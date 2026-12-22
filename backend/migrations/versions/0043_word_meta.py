"""Optional metadata for managed keyword collections."""
from alembic import op
import sqlalchemy as sa

revision='0043_word_meta'
down_revision='0042_historical_word_lists'
branch_labels=depends_on=None


def upgrade():
    op.create_table('historical_word_meta',sa.Column('id',sa.String(36),primary_key=True),
                    sa.Column('shared',sa.Integer(),nullable=False),sa.Column('content',sa.Text(),nullable=False))


def downgrade():
    op.drop_table('historical_word_meta')
